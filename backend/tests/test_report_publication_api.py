"""Human document publication preserves exact pins, authority and atomic history."""

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.digests import payload_digest
from app.db.seeds.workspaces import COMPANY_HISTORY_ID, DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    Board,
    DataSource,
    ExperimentResponseResult,
    MeasurementChannel,
    ReportPublication,
    ReportPublicationCitation,
    ReportPublicationItem,
    Role,
    UnitAlias,
    UserSession,
    WorkspaceMembership,
)
from app.schemas.report_publication import PublicationManifest, manifest_digest
from app.services import report_publication
from app.services.run_data_revisions import bump_run_data_revisions
from tests.artifact_fixtures import (
    _archive_artifact,
    _kpi_spec,
    _markdown_spec,
    _table_spec,
    _timeseries_spec,
    complete_materialization,
)
from tests.artifact_fixtures import artifact_study as artifact_study
from tests.artifact_fixtures import series_study as series_study
from tests.report_publication_fixtures import (
    ACKNOWLEDGED,
    BOARD,
    _artifact,
    _pin,
    _place,
    _publish,
    _published,
)
from tests.report_publication_fixtures import items as items
from tests.report_publication_fixtures import study as study

pytestmark = pytest.mark.integration


def _detail(study, publication_id):
    read = study.client.get(f"/api/report-publications/{publication_id}")
    assert read.status_code == 200, read.text
    return read.json()


def _counts(engine):
    with Session(engine) as db:
        return tuple(
            db.query(model).count()
            for model in (ReportPublication, ReportPublicationItem, ReportPublicationCitation)
        )


def test_a_human_scientist_publishes_exact_pins_the_manifest_reproduces(study, items):
    _place(study, items)
    published = _published(study, items)
    publication_id = published.json()["result"]["id"]
    assert published.headers["Location"] == f"/api/report-publications/{publication_id}"
    assert published.headers["Cache-Control"] == "private, no-store"
    assert published.json()["result"] == {
        "kind": "report_publication",
        "id": publication_id,
        "record_revision": "1",
    }

    detail = _detail(study, publication_id)
    edition = detail["publication"]
    assert edition["board_id"] == str(BOARD)
    assert edition["board_revision"] == 3
    assert edition["edition_number"] == 1
    assert edition["item_count"] == 4
    assert edition["chart_panel_count"] == 1
    assert edition["renderer_profile"] == "publication-v1"
    assert edition["publisher"]["principal_type"] == "user"
    assert edition["source_status"] == {
        "source_state": "current",
        "definition_state": "current",
        "evidence_state": "current",
        "reasons": [],
    }

    manifest = PublicationManifest.model_validate_json(json.dumps(detail["manifest"]))
    assert manifest_digest(manifest) == edition["manifest_hash"]
    assert [item.item_key for item in manifest.items] == ["chart", "table", "kpi", "narrative"]
    assert [item.position for item in manifest.items] == [0, 1, 2, 3]
    for pin, item in zip(items, manifest.items, strict=True):
        assert str(item.materialization_id) == pin["materialization_id"]
        assert str(item.version_id) == pin["version_id"]
        assert payload_digest(item.payload.model_dump(mode="json")) == item.payload_hash
        assert item.author is not None and item.authorship == "human"
    assert manifest.items[0].caption == "Titer over time"
    assert manifest.items[1].coverage is not None
    assert manifest.items[1].coverage.cells == 2
    assert manifest.items[1].coverage.cells_missing == 0
    assert manifest.items[3].citations[0].evidence_item_key == "chart"
    assert manifest.items[3].citations[0].materialization_id == manifest.items[0].materialization_id
    assert {pin.run_id for pin in manifest.evidence.runs} == set(study.run_ids)
    assert {pin.experiment_id for pin in manifest.evidence.experiments} == {study.experiment_id}
    assert len(manifest.evidence.sources) == 2
    assert [pin.method for pin in manifest.evidence.specs] == ["sample_mean:v1"]
    assert {pin.sample_role for pin in manifest.evidence.conditions} == {"control", "treatment"}
    assert manifest.counts.items == 4 and manifest.counts.chart_panels == 1
    assert {entry.subject for entry in manifest.acknowledgements} == {
        "narrative",
        "sources_and_quality",
        "warnings",
        "pins",
    }
    assert _counts(study.engine) == (1, 4, 1)

    listed = study.client.get("/api/report-publications", params={"board_id": str(BOARD)})
    assert listed.status_code == 200, listed.text
    assert [entry["id"] for entry in listed.json()["items"]] == [publication_id]

    second = _published(study, items).json()["result"]["id"]
    assert _detail(study, second)["publication"]["edition_number"] == 2


def test_publication_freezes_the_layout_of_each_board_item(study):
    artifact, head = _artifact(study, _timeseries_spec(study))
    half = {"width": "half", "page_break_before": False}
    full = {"width": "full", "page_break_before": True}
    layouts = [half, half, full]
    keys = ["left", "right", "next-page"]
    document = {
        "title": "Titer study",
        "items": [
            {"item_key": key, "artifact_id": artifact["id"], "layout": layout}
            for key, layout in zip(keys, layouts, strict=True)
        ],
    }
    created = study.client.post(
        "/api/boards", json=document, headers={"Idempotency-Key": str(uuid4())}
    )
    assert created.status_code == 201, created.text
    board_id = created.json()["result"]["id"]
    path = f"/api/boards/{board_id}"
    board = study.client.get(path)
    assert board.status_code == 200, board.text
    assert [item["layout"] for item in board.json()["items"]] == layouts

    published = _published(study, [_pin(key, artifact, head) for key in keys], board=board_id)
    publication_id = published.json()["result"]["id"]
    edition = _detail(study, publication_id)
    assert [item["layout"] for item in edition["manifest"]["items"]] == layouts

    document["items"][0]["layout"] = full
    updated = study.client.put(
        path,
        json=document,
        headers={"Idempotency-Key": str(uuid4()), "If-Match": board.headers["ETag"]},
    )
    assert updated.status_code == 200, updated.text
    assert study.client.get(path).json()["items"][0]["layout"] == full
    assert _detail(study, publication_id) == edition


def test_a_report_may_fill_each_size_budget_but_not_exceed_it(study, items, monkeypatch, subtests):
    chart = items[0]
    items = [chart, {**chart, "item_key": "second-chart"}]
    _place(study, items)
    first = _published(study, items).json()["result"]["id"]
    counts = _detail(study, first)["manifest"]["counts"]
    limits = {
        "chart_panels": "REPORT_CHART_PANEL_LIMIT",
        "retained_points": "REPORT_RETAINED_POINT_LIMIT",
        "payload_bytes": "PAYLOAD_BYTES_MAX",
    }
    before = _counts(study.engine)
    for budget, limit in limits.items():
        with subtests.test(budget=budget), monkeypatch.context() as patched:
            patched.setattr(report_publication, limit, counts[budget] - 1)
            refused = _publish(study, items)
            assert refused.status_code == 413, refused.text
            assert refused.json()["detail"] == {
                "code": "publication_too_large",
                "budget": budget,
                "used": counts[budget],
            }
            assert _counts(study.engine) == before

    for budget, limit in limits.items():
        monkeypatch.setattr(report_publication, limit, counts[budget])
    _published(study, items)


def test_a_kpi_only_edition_pins_its_contributors_conditions_and_uploads(study, monkeypatch):
    control, treatment = study.run_ids
    kpi, kpi_head = _artifact(study, _kpi_spec(study))
    _place(study, [_pin("kpi", kpi, kpi_head)])
    with monkeypatch.context() as patched:
        patched.setattr(report_publication, "SOURCE_PIN_LIMIT", 1)
        refused = _publish(study, [_pin("kpi", kpi, kpi_head)])
    assert refused.status_code == 413, refused.text
    assert refused.json()["detail"] == {
        "code": "publication_too_large",
        "budget": "sources",
        "used": 2,
    }
    assert _counts(study.engine) == (0, 0, 0)
    published = _published(study, [_pin("kpi", kpi, kpi_head)])

    detail = _detail(study, published.json()["result"]["id"])
    manifest = PublicationManifest.model_validate_json(json.dumps(detail["manifest"]))
    contributors = manifest.items[0].payload.contributors
    assert [item.run_id for item in contributors if item.sample_role == "control"] == [control]
    assert {
        (pin.run_id, pin.sample_role, pin.block_label) for pin in manifest.evidence.conditions
    } == {(control, "control", None), (treatment, "treatment", None)}
    with Session(study.engine) as db:
        uploads = set(
            db.execute(
                select(DataSource.id, DataSource.checksum).where(
                    DataSource.run_id.in_(study.run_ids)
                )
            ).all()
        )
    assert len(uploads) == 2
    assert {(pin.data_source_id, pin.source_sha256) for pin in manifest.evidence.sources} == uploads


def test_later_changes_never_move_old_pins(study, items):
    _place(study, items)
    publication_id = _published(study, items).json()["result"]["id"]
    before = _detail(study, publication_id)

    chart_id = items[0]["artifact_id"]
    etag = study.client.get(f"/api/artifacts/{chart_id}").headers["ETag"]
    versioned = study.client.post(
        f"/api/artifacts/{chart_id}/versions",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": etag},
        json={"spec": _timeseries_spec(study, point_budget=4)},
    )
    complete_materialization(study, versioned)
    with Session(study.engine) as db:
        bump_run_data_revisions(db, workspace_id=DEVELOPMENT_SANDBOX_ID, run_ids=[study.run_ids[0]])
        db.commit()
    _archive_artifact(study, items[2]["artifact_id"])

    after = _detail(study, publication_id)
    assert after["manifest"] == before["manifest"]
    assert after["publication"]["manifest_hash"] == before["publication"]["manifest_hash"]
    assert after["publication"]["source_status"] == {
        "source_state": "newer",
        "definition_state": "newer",
        "evidence_state": "newer",
        "reasons": ["run_changed"],
    }
    with Session(study.engine) as db:
        for statement in (
            "UPDATE report_publications SET title = 'Edited' WHERE id = :id",
            "DELETE FROM report_publications WHERE id = :id",
            "UPDATE report_publication_items SET caption = 'Edited' WHERE publication_id = :id",
            "DELETE FROM report_publication_citations WHERE publication_id = :id",
            "TRUNCATE report_publication_items CASCADE",
        ):
            with pytest.raises(IntegrityError) as refused:
                db.execute(text(statement), {"id": publication_id})
            assert refused.value.orig.sqlstate == "23514", statement
            db.rollback()
    assert _detail(study, publication_id)["manifest"] == before["manifest"]


@pytest.mark.parametrize("mutation", ["run", "catalogue"])
def test_a_concurrent_source_change_publishes_nothing(study, items, monkeypatch, mutation):
    _place(study, items)
    from app.services import report_publication as service

    original = service.resolve_pins

    def mutate_after_resolving(db, workspace_id, body):
        resolved = original(db, workspace_id, body)
        with Session(study.engine) as other:
            if mutation == "run":
                bump_run_data_revisions(
                    other, workspace_id=DEVELOPMENT_SANDBOX_ID, run_ids=[study.run_ids[1]]
                )
            else:
                other.add(
                    UnitAlias(unit_id=study.catalogue["unit_id"], alias="titer mass per volume")
                )
            other.commit()
        return resolved

    monkeypatch.setattr(service, "resolve_pins", mutate_after_resolving)
    refused = _publish(study, items)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "publication_inputs_changed"
    expected = ["run_changed"] if mutation == "run" else ["catalogue_changed"]
    assert refused.json()["detail"]["reasons"] == expected
    monkeypatch.undo()
    assert _counts(study.engine) == (0, 0, 0)
    assert study.client.get("/api/report-publications").json()["items"] == []


def test_items_with_different_run_revisions_are_incoherent(study):
    first, first_head = _artifact(study, _timeseries_spec(study))
    with Session(study.engine) as db:
        bump_run_data_revisions(db, workspace_id=DEVELOPMENT_SANDBOX_ID, run_ids=[study.run_ids[0]])
        db.commit()
    second, second_head = _artifact(study, {**_timeseries_spec(study), "title": "Later chart"})

    _place(study, [_pin("old", first, first_head), _pin("new", second, second_head)])
    both = _publish(study, [_pin("old", first, first_head), _pin("new", second, second_head)])
    assert both.status_code == 409, both.text
    assert both.json()["detail"] == {
        "code": "publication_items_incoherent",
        "identities": ["run"],
    }

    _place(study, [_pin("old", first, first_head)])
    stale = _publish(study, [_pin("old", first, first_head)])
    assert stale.status_code == 409, stale.text
    assert stale.json()["detail"]["code"] == "publication_inputs_changed"
    assert stale.json()["detail"]["reasons"] == ["run_changed"]
    assert _counts(study.engine) == (0, 0, 0)
    _place(study, [_pin("new", second, second_head)])
    assert _publish(study, [_pin("new", second, second_head)]).status_code == 201


def test_only_a_human_scientist_may_publish_and_a_viewer_may_read(study, items, api_client):
    _place(study, items)
    human = study.actor

    with Session(study.engine) as db:
        membership = db.scalar(
            select(WorkspaceMembership).where(
                WorkspaceMembership.workspace_id == DEVELOPMENT_SANDBOX_ID,
                WorkspaceMembership.user_id == human.id,
            )
        )
        membership_id, original_role = membership.id, membership.role_id
        membership.role_id = db.query(Role.id).filter_by(name="technician").scalar()
        db.commit()
    low = _publish(study, items)
    assert low.status_code == 403, low.text
    assert low.json()["detail"]["code"] == "workspace_permission_denied"
    with Session(study.engine) as db:
        db.get_one(WorkspaceMembership, membership_id).role_id = original_role
        db.commit()

    delegated = human.model_copy(update={"credential_type": "delegated"})
    api_client(principal=delegated, client=study.client)
    refused = _publish(study, items)
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"]["code"] == "human_publisher_required"
    assert study.client.get("/api/report-publications").status_code == 200
    assert _counts(study.engine) == (0, 0, 0)

    with Session(study.engine) as db:
        session_id = uuid4()
        db.add(UserSession(id=session_id, user_id=human.id, current_token_id=uuid4().hex))
        db.commit()
    signed_in = human.model_copy(
        update={
            "credential_type": "session",
            "session_id": session_id,
            "credential_expires_at": datetime.now(timezone.utc) + timedelta(minutes=10),
        }
    )
    api_client(principal=signed_in, client=study.client)
    published = _published(study, items)
    edition = _detail(study, published.json()["result"]["id"])["publication"]
    assert edition["publisher"]["credential_kind"] == "session"
    assert edition["publisher"]["principal_id"] == str(human.id)

    api_client(principal=human, client=study.client)
    with Session(study.engine) as db, db.begin():
        viewer = db.query(Role.id).filter_by(name="viewer").scalar()
        db.get_one(WorkspaceMembership, membership_id).role_id = viewer
    assert study.client.get("/api/report-publications").status_code == 200
    assert study.client.get(f"/api/report-publications/{edition['id']}").status_code == 200
    assert _publish(study, items).status_code == 403
    assert _counts(study.engine) == (1, 4, 1)


def test_an_empty_series_item_or_a_kpi_without_a_result_blocks_publication(study):
    with Session(study.engine) as db:
        db.execute(delete(ExperimentResponseResult))
        db.execute(delete(MeasurementChannel).where(MeasurementChannel.run_id == study.run_ids[1]))
        db.commit()
    kpi, kpi_head = _artifact(study, _kpi_spec(study, statistic="eligible_count"))
    assert kpi_head["payload"]["eligible_count"] == 0
    _place(study, [_pin("kpi", kpi, kpi_head)])
    refused = _publish(study, [_pin("kpi", kpi, kpi_head)])
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == {"code": "publication_item_empty", "item_key": "kpi"}

    chart, chart_head = _artifact(study, _timeseries_spec(study, run_ids=[str(study.run_ids[1])]))
    assert chart_head["payload"]["retained_point_count"] == 0
    _place(study, [_pin("chart", chart, chart_head)])
    refused = _publish(study, [_pin("chart", chart, chart_head)])
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == {"code": "publication_item_empty", "item_key": "chart"}

    table, table_head = _artifact(study, _table_spec(study))
    _place(study, [_pin("table", table, table_head)])
    published = _published(study, [_pin("table", table, table_head)])
    manifest = _detail(study, published.json()["result"]["id"])["manifest"]
    assert manifest["items"][0]["coverage"] == {
        "cells": 2,
        "cells_with_result": 0,
        "cells_missing": 2,
    }


def test_pins_must_be_current_correspond_and_be_visible(study):
    chart, old_head = _artifact(study, _timeseries_spec(study))
    table, table_head = _artifact(study, _table_spec(study))
    versioned = study.client.post(
        f"/api/artifacts/{chart['id']}/versions",
        headers={
            "Idempotency-Key": str(uuid4()),
            "If-Match": study.client.get(f"/api/artifacts/{chart['id']}").headers["ETag"],
        },
        json={"spec": _timeseries_spec(study, point_budget=4)},
    )
    complete_materialization(study, versioned)

    _place(study, [_pin("chart", chart, old_head)])
    older = _publish(study, [_pin("chart", chart, old_head)])
    assert older.status_code == 409, older.text
    assert older.json()["detail"]["code"] == "publication_definition_not_current"

    borrowed = _publish(study, [_pin("chart", chart, table_head)])
    assert borrowed.status_code == 409, borrowed.text
    assert borrowed.json()["detail"]["code"] == "publication_pin_mismatch"

    unknown = uuid4()
    hidden = _publish(study, [_pin("chart", {"id": str(unknown)}, old_head)])
    assert hidden.status_code == 404
    assert hidden.json()["detail"] == {"code": "not_found"}
    assert str(unknown) not in hidden.text
    assert _counts(study.engine) == (0, 0, 0)


def test_a_citation_must_name_the_evidence_the_edition_pins(study):
    chart, chart_head = _artifact(study, _timeseries_spec(study))
    narrative, narrative_head = _artifact(study, _markdown_spec(chart_head["id"]))
    cited = {"evidence_item_key": "chart", "materialization_id": chart_head["id"]}

    _place(
        study,
        [
            _pin("chart", chart, chart_head),
            _pin("narrative", narrative, narrative_head, citations=[cited]),
        ],
    )
    unacknowledged = _publish(
        study, [_pin("chart", chart, chart_head), _pin("narrative", narrative, narrative_head)]
    )
    assert unacknowledged.status_code == 409, unacknowledged.text
    assert unacknowledged.json()["detail"]["code"] == "publication_citation_unresolved"

    versioned = study.client.post(
        f"/api/artifacts/{chart['id']}/versions",
        headers={
            "Idempotency-Key": str(uuid4()),
            "If-Match": study.client.get(f"/api/artifacts/{chart['id']}").headers["ETag"],
        },
        json={"spec": _timeseries_spec(study, point_budget=4)},
    )
    complete_materialization(study, versioned)
    newer = study.client.get(f"/api/artifacts/{chart['id']}").json()
    _place(
        study,
        [
            _pin("chart", chart, newer["head_materialization"]),
            _pin("narrative", narrative, narrative_head, citations=[cited]),
        ],
    )
    moved = _publish(
        study,
        [
            _pin("chart", chart, newer["head_materialization"]),
            _pin("narrative", narrative, narrative_head, citations=[cited]),
        ],
    )
    assert moved.status_code == 409, moved.text
    assert moved.json()["detail"] == {
        "code": "publication_citation_unresolved",
        "item_key": "narrative",
        "evidence_item_key": "chart",
    }
    assert _counts(study.engine) == (0, 0, 0)

    partial = dict(ACKNOWLEDGED, warnings=False)
    unreviewed = study.client.post(
        f"/api/boards/{BOARD}/publish",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": f'"board:{BOARD}:1"'},
        json={
            "title": "Titer study",
            "items": [_pin("chart", chart, newer["head_materialization"])],
            "acknowledgements": partial,
        },
    )
    assert unreviewed.status_code == 422, unreviewed.text


def test_preconditions_rollback_replay_and_the_capability_gate(study, items, monkeypatch):
    _place(study, items)
    malformed = _publish(study, items, if_match='"artifact:%s:3"' % BOARD)
    assert malformed.status_code == 412
    absent = study.client.post(
        f"/api/boards/{BOARD}/publish",
        headers={"Idempotency-Key": str(uuid4())},
        json={"title": "Titer study", "items": items, "acknowledgements": ACKNOWLEDGED},
    )
    assert absent.status_code == 428
    assert absent.json()["detail"]["code"] == "precondition_required"
    other_board = _publish(study, items, if_match=f'"board:{uuid4()}:3"')
    assert other_board.status_code == 412
    assert other_board.json()["detail"]["code"] == "precondition_failed"
    keyless = study.client.post(
        f"/api/boards/{BOARD}/publish",
        headers={"If-Match": f'"board:{BOARD}:3"'},
        json={"title": "Titer study", "items": items, "acknowledgements": ACKNOWLEDGED},
    )
    assert keyless.status_code == 422
    assert keyless.json()["detail"]["code"] == "idempotency_key_required"

    with monkeypatch.context() as patched:
        patched.setattr(
            report_publication, "log_event", Mock(side_effect=RuntimeError("audit write failed"))
        )
        with pytest.raises(RuntimeError, match="audit write failed"):
            _publish(study, items)
    assert _counts(study.engine) == (0, 0, 0)

    key = str(uuid4())
    first = _published(study, items, key=key)
    replay = _publish(study, items, key=key)
    assert replay.status_code == 201, replay.text
    assert replay.headers["Command-Replayed"] == "true"
    assert replay.json() == first.json()
    assert _counts(study.engine) == (1, 4, 1)
    mismatched = _publish(study, items, key=key, title="Another title")
    assert mismatched.status_code == 409
    assert mismatched.json()["detail"]["code"] == "idempotency_key_mismatch"

    monkeypatch.setenv("FEATURE_REPORTS_ENABLED", "false")
    gated = _publish(study, items)
    assert gated.status_code == 404
    assert gated.json()["detail"] == {"code": "capability_unavailable", "capability": "reports"}
    assert study.client.get("/api/report-publications").status_code == 200


def test_publication_uses_board_order_and_caption_with_exact_current_pins(study, items):
    _place(study, items, title="Board title", binding="current")
    reviewed = [dict(item, caption="Request caption") for item in reversed(items)]
    answer = _published(study, reviewed, title="Request title")
    manifest = _detail(study, answer.json()["result"]["id"])["manifest"]
    assert manifest["title"] == "Board title"
    assert [item["item_key"] for item in manifest["items"]] == [
        "chart",
        "table",
        "kpi",
        "narrative",
    ]
    assert manifest["items"][0]["caption"] == "Titer over time"
    missing = _publish(study, items[:1])
    assert missing.status_code == 409, missing.text
    assert missing.json()["detail"] == {"code": "publication_pin_mismatch"}
    chart_id = items[0]["artifact_id"]
    changed = study.client.post(
        f"/api/artifacts/{chart_id}/versions",
        headers={
            "Idempotency-Key": str(uuid4()),
            "If-Match": study.client.get(f"/api/artifacts/{chart_id}").headers["ETag"],
        },
        json={"spec": _timeseries_spec(study, point_budget=4)},
    )
    complete_materialization(study, changed)
    refused = _publish(study, items)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "publication_definition_not_current"
    assert _counts(study.engine) == (1, 4, 1)


def test_board_edit_between_visibility_read_and_publish_conflicts(study, items, monkeypatch):
    from app.api.endpoints import report_publications as endpoint

    reviewed_etag = _place(study, items)
    original = endpoint.visible_board
    edited = False

    def edit_after_read(db, workspace_id, board_id):
        nonlocal edited
        board = original(db, workspace_id, board_id)
        if not edited:
            edited = True
            _place(study, items, title="Edited after review")
        return board

    monkeypatch.setattr(endpoint, "visible_board", edit_after_read)
    refused = _publish(study, items, if_match=reviewed_etag)
    assert refused.status_code == 412, refused.text
    assert refused.json()["detail"] == {
        "code": "precondition_failed",
        "current_record_revision": "4",
        "etag": f'"board:{BOARD}:4"',
    }
    assert _counts(study.engine) == (0, 0, 0)
    with Session(study.engine) as db:
        assert (
            db.scalar(
                text("SELECT count(*) FROM command_receipts WHERE operation = 'reports.publish'")
            )
            == 0
        )
        assert (
            db.scalar(
                text("SELECT count(*) FROM audit_logs WHERE target_type = 'report_publication'")
            )
            == 0
        )


def test_publication_requires_a_visible_active_board(study, items):
    etag = _place(study, items)
    foreign = uuid4()
    with Session(study.engine) as db, db.begin():
        db.add(
            Board(
                id=foreign,
                workspace_id=COMPANY_HISTORY_ID,
                title="Hidden",
                state="active",
                record_revision=1,
                item_count=0,
                principal_id=DEVELOPER_USER_ID,
                principal_type="user",
                actor_name="Developer",
                credential_kind="development",
            )
        )
    for board_id in (foreign, uuid4()):
        hidden = _publish(study, items, board=board_id, if_match=etag)
        assert hidden.status_code == 404, hidden.text
        assert hidden.json()["detail"] == {"code": "not_found"}

    archived = study.client.post(
        f"/api/boards/{BOARD}/archive",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": etag},
    )
    assert archived.status_code == 200, archived.text
    kept = study.client.get(f"/api/boards/{BOARD}")
    assert [
        citation["materialization_id"]
        for item in kept.json()["items"]
        for citation in item["citations"]
    ] == [items[0]["materialization_id"]]
    refused = _publish(study, items, if_match=kept.headers["ETag"])
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == {"code": "board_archived"}
    assert _counts(study.engine) == (0, 0, 0)


def test_a_narrative_publishes_without_run_evidence(study):
    artifact, head = _artifact(study, _markdown_spec())
    items = [_pin("first", artifact, head)]
    _place(study, items)
    result = _published(study, items)
    manifest = _detail(study, result.json()["result"]["id"])["manifest"]
    assert len(manifest["items"]) == 1
    assert manifest["evidence"]["runs"] == []


def test_an_artifact_archived_after_placement_stays_on_the_board_and_publication_names_it(
    study, items
):
    _place(study, items)
    _archive_artifact(study, items[2]["artifact_id"])

    _place(study, items, title="Titer study, revised")
    refused = _publish(study, items, title="Titer study, revised")
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == {"code": "publication_artifact_archived", "item_key": "kpi"}
    assert _counts(study.engine) == (0, 0, 0)

    _place(study, [item for item in items if item["item_key"] != "kpi"])
    published = _publish(study, [item for item in items if item["item_key"] != "kpi"])
    assert published.status_code == 201, published.text
