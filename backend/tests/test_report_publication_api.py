"""Human publication of a document board: exact pins, races, denials and immutable reads."""

import hashlib
import json
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import capabilities
from app.core.auth import require_auth
from app.core.rate_limit import limiter
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import (
    COMPANY_HISTORY_ID,
    COMPANY_SCIENTIST_USER_ID,
    DEVELOPER_USER_ID,
    DEVELOPMENT_SANDBOX_ID,
)
from app.main import app
from app.models.domain import (
    Board,
    ExperimentResponseResult,
    Measurement,
    MeasurementType,
    ReportExportFile,
    ReportPublication,
    ReportPublicationCitation,
    ReportPublicationItem,
    Role,
    Run,
    ServicePrincipal,
    Unit,
    UserSession,
    WorkspaceMembership,
)
from app.schemas.auth import Principal, WorkspaceAccess
from app.schemas.report_publication import PublicationManifest, manifest_digest
from app.services.artifact_canonical import payload_digest
from app.services.report_publications import load_publication_manifest
from app.services.run_data_revisions import bump_run_data_revisions
from app.workers.export_control import load_manifest
from tests.artifact_fixtures import build_study
from tests.test_artifacts_api import _kpi_spec, _markdown_spec, _table_spec, _timeseries_spec
from tests.test_export_control import _attach, _claim
from tests.test_report_exports_api import register_worker

pytestmark = pytest.mark.integration

BOARD = UUID("7d5b2a1c-4e3f-4a6b-9c8d-1e2f3a4b5c6d")


@pytest.fixture
def study(guarded_database, monkeypatch, tmp_path):
    limiter.reset()
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    monkeypatch.setenv("FEATURE_PLANNING_ENABLED", "true")
    monkeypatch.setenv("FEATURE_RESPONSES_ENABLED", "true")
    monkeypatch.setenv("FEATURE_ARTIFACTS_ENABLED", "true")
    monkeypatch.setenv("FEATURE_REPORTS_ENABLED", "true")
    monkeypatch.setattr(
        capabilities,
        "IMPLEMENTED_CAPABILITIES",
        frozenset({"planning", "responses", "artifacts", "reports"}),
    )
    engine = create_engine(guarded_database.database_url)
    with Session(engine) as db:
        seed_development(db)
        unit = Unit(id=uuid4(), symbol="g/L-report", name="synthetic g/L", unit_type="concentration")
        db.add(unit)
        db.flush()
        metric = MeasurementType(
            id=uuid4(),
            code="synthetic_report_titer",
            name="Synthetic report titer",
            data_type="numeric",
            default_unit_id=unit.id,
            is_active=True,
            is_reviewed=True,
            current_version=1,
        )
        db.add(metric)
        db.add(Board(id=BOARD, workspace_id=DEVELOPMENT_SANDBOX_ID, title="Titer study",
                     mode="document", state="active", record_revision=2, item_count=0,
                     principal_id=DEVELOPER_USER_ID, principal_type="user",
                     actor_name="Developer", credential_kind="development"))
        db.commit()
        catalogue = dict(unit_id=unit.id, metric_id=metric.id)
    actor = Principal(
        id=DEVELOPER_USER_ID,
        display_name="Developer",
        principal_type="user",
        roles=["scientist"],
        active_workspace=WorkspaceAccess(
            id=DEVELOPMENT_SANDBOX_ID, slug="development-sandbox", name="Sandbox", role="scientist"
        ),
    )
    app.dependency_overrides[require_auth] = lambda: actor
    try:
        with TestClient(app) as client:
            yield build_study(client, engine, actor, catalogue, tmp_path)
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def _artifact(study, spec):
    created = study.client.post(
        "/api/artifacts", headers={"Idempotency-Key": str(uuid4())}, json={"spec": spec}
    )
    assert created.status_code == 201, created.text
    detail = study.client.get(f"/api/artifacts/{created.json()['result']['id']}").json()
    return detail["artifact"], detail["head_materialization"]


def _pin(key, artifact, head, **extra):
    return {
        "item_key": key,
        "artifact_id": artifact["id"],
        "version_id": head["version_id"],
        "materialization_id": head["id"],
        **extra,
    }


def _document(study):
    chart, chart_head = _artifact(study, _timeseries_spec(study))
    table, table_head = _artifact(study, _table_spec(study))
    kpi, kpi_head = _artifact(study, _kpi_spec(study))
    narrative, narrative_head = _artifact(study, _markdown_spec(chart_head["id"]))
    return [
        _pin("chart", chart, chart_head, caption="Titer over time"),
        _pin("table", table, table_head),
        _pin("kpi", kpi, kpi_head),
        _pin(
            "narrative",
            narrative,
            narrative_head,
            citations=[{"evidence_item_key": "chart", "materialization_id": chart_head["id"]}],
        ),
    ]


ACKNOWLEDGED = {
    "narrative": True,
    "sources_and_quality": True,
    "warnings": True,
    "pins": True,
}


def _place(study, items, *, mode="document", title="Titer study", binding="pinned"):
    body = {"title": title, "mode": mode, "items": [
        {"item_key": item["item_key"], "artifact_id": item["artifact_id"],
         "binding": binding,
         "pinned_materialization_id": item["materialization_id"] if binding == "pinned" else None,
         "caption": item.get("caption"), "citations": item.get("citations", [])}
        for item in items
    ]}
    response = study.client.put(
        f"/api/boards/{BOARD}", json=body,
        headers={"Idempotency-Key": str(uuid4()),
                 "If-Match": study.client.get(f"/api/boards/{BOARD}").headers["ETag"]},
    )
    assert response.status_code == 200, response.text
    return study.client.get(f"/api/boards/{BOARD}").headers["ETag"]


def _publish(study, items, *, board=BOARD, key=None, if_match=None, title="Titer study"):
    headers = {"Idempotency-Key": key or str(uuid4())}
    headers["If-Match"] = (study.client.get(f"/api/boards/{board}").headers["ETag"]
                           if if_match is None else if_match)
    return study.client.post(
        f"/api/boards/{board}/publish",
        headers=headers,
        json={"title": title, "items": items, "acknowledgements": ACKNOWLEDGED},
    )


def _published(study, items, **kwargs):
    answer = _publish(study, items, **kwargs)
    assert answer.status_code == 201, answer.text
    return answer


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


def test_a_human_scientist_publishes_exact_pins_the_manifest_reproduces(study):
    items = _document(study)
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


def test_later_changes_never_move_old_pins(study):
    items = _document(study)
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
    assert versioned.status_code == 200, versioned.text
    with Session(study.engine) as db:
        bump_run_data_revisions(db, workspace_id=DEVELOPMENT_SANDBOX_ID, run_ids=[study.run_ids[0]])
        db.commit()
    kpi_id = items[2]["artifact_id"]
    archived = study.client.post(
        f"/api/artifacts/{kpi_id}/archive",
        headers={
            "Idempotency-Key": str(uuid4()),
            "If-Match": study.client.get(f"/api/artifacts/{kpi_id}").headers["ETag"],
        },
    )
    assert archived.status_code == 200, archived.text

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
def test_a_concurrent_source_change_publishes_nothing(study, monkeypatch, mutation):
    items = _document(study)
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
                other.execute(text("UPDATE scientific_catalog_epoch SET revision = revision + 1"))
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


def test_only_a_human_scientist_may_publish(study):
    items = _document(study)
    _place(study, items)
    human = app.dependency_overrides[require_auth]()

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
        db.get(WorkspaceMembership, membership_id).role_id = original_role
        db.commit()

    service_id = uuid4()
    with Session(study.engine) as db:
        db.add(ServicePrincipal(id=service_id, name="Agent", api_key_hash="f" * 64))
        db.flush()
        db.add(
            WorkspaceMembership(
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                service_principal_id=service_id,
                role_id=db.query(Role.id).filter_by(name="scientist").scalar(),
            )
        )
        db.commit()
    agent = Principal(
        id=service_id,
        display_name="Agent",
        principal_type="service",
        roles=[],
        credential_type="api_key",
        api_key_hash="f" * 64,
        active_workspace=human.active_workspace,
    )
    app.dependency_overrides[require_auth] = lambda: agent
    service_response = _publish(study, items)
    assert service_response.status_code == 403, service_response.text
    assert service_response.json()["detail"]["code"] == "human_publisher_required"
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
    app.dependency_overrides[require_auth] = lambda: signed_in
    published = _published(study, items)
    edition = _detail(study, published.json()["result"]["id"])["publication"]
    assert edition["publisher"]["credential_kind"] == "session"
    assert edition["publisher"]["principal_id"] == str(human.id)


def test_an_empty_series_item_or_a_kpi_without_a_result_blocks_publication(study):
    with Session(study.engine) as db:
        db.execute(delete(ExperimentResponseResult))
        db.execute(delete(Measurement).where(Measurement.run_id == study.run_ids[1]))
        db.commit()
    kpi, kpi_head = _artifact(study, _kpi_spec(study, statistic="eligible_count"))
    assert kpi_head["payload"]["eligible_count"] == 0
    _place(study, [_pin("kpi", kpi, kpi_head)])
    refused = _publish(study, [_pin("kpi", kpi, kpi_head)])
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == {"code": "publication_item_empty", "item_key": "kpi"}

    chart, chart_head = _artifact(
        study, _timeseries_spec(study, run_ids=[str(study.run_ids[1])])
    )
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
    assert versioned.status_code == 200, versioned.text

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

    _place(study, [_pin("chart", chart, chart_head),
                   _pin("narrative", narrative, narrative_head, citations=[cited])])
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
    assert versioned.status_code == 200, versioned.text
    newer = study.client.get(f"/api/artifacts/{chart['id']}").json()
    _place(study, [_pin("chart", chart, newer["head_materialization"]),
                   _pin("narrative", narrative, narrative_head, citations=[cited])])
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


def test_preconditions_replay_and_the_capability_gate(study, monkeypatch):
    items = _document(study)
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


def test_reads_are_private_paged_scoped_and_generic(study):
    items = _document(study)
    _place(study, items)
    published = [_published(study, items).json()["result"]["id"] for _ in range(3)]
    listed = study.client.get("/api/report-publications", params={"limit": 2})
    assert listed.status_code == 200, listed.text
    assert listed.headers["Cache-Control"] == "private, no-store"
    page = listed.json()
    assert [entry["id"] for entry in page["items"]] == published[::-1][:2]
    assert [entry["edition_number"] for entry in page["items"]] == [3, 2]
    rest = study.client.get(
        "/api/report-publications", params={"limit": 2, "cursor": page["next_cursor"]}
    )
    assert [entry["id"] for entry in rest.json()["items"]] == [published[0]]
    foreign = study.client.get(
        "/api/report-publications",
        params={"limit": 2, "cursor": page["next_cursor"], "board_id": str(uuid4())},
    )
    assert foreign.status_code == 422
    assert foreign.json()["detail"]["code"] == "invalid_cursor"

    unknown = uuid4()
    hidden = study.client.get(f"/api/report-publications/{unknown}")
    assert hidden.status_code == 404
    assert hidden.json()["detail"] == {"code": "not_found"}
    assert str(unknown) not in hidden.text
    assert hidden.headers["Cache-Control"] == "private, no-store"
    detail = study.client.get(f"/api/report-publications/{published[0]}")
    assert detail.headers["ETag"] == f'"report_publication:{published[0]}:1"'


def test_strict_audit_failure_publishes_nothing(study, monkeypatch):
    items = _document(study)
    _place(study, items)
    from app.services import report_publication as service

    def refuse(*args, **kwargs):
        raise RuntimeError("audit chain unavailable")

    monkeypatch.setattr(service, "log_event", refuse)
    with pytest.raises(RuntimeError):
        _publish(study, items)
    monkeypatch.undo()
    assert _counts(study.engine) == (0, 0, 0)


def test_publication_uses_board_order_and_caption_with_exact_current_pins(study):
    items = _document(study)
    _place(study, items, title="Board title", binding="current")
    reviewed = [dict(item, caption="Request caption") for item in reversed(items)]
    answer = _published(study, reviewed, title="Request title")
    manifest = _detail(study, answer.json()["result"]["id"])["manifest"]
    assert manifest["title"] == "Board title"
    assert [item["item_key"] for item in manifest["items"]] == [
        "chart", "table", "kpi", "narrative",
    ]
    assert manifest["items"][0]["caption"] == "Titer over time"
    missing = _publish(study, items[:1])
    assert missing.status_code == 409, missing.text
    assert missing.json()["detail"] == {"code": "publication_pin_mismatch"}
    chart_id = items[0]["artifact_id"]
    changed = study.client.post(
        f"/api/artifacts/{chart_id}/versions",
        headers={"Idempotency-Key": str(uuid4()),
                 "If-Match": study.client.get(f"/api/artifacts/{chart_id}").headers["ETag"]},
        json={"spec": _timeseries_spec(study, point_budget=4)},
    )
    assert changed.status_code == 200, changed.text
    refused = _publish(study, items)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "publication_definition_not_current"
    assert _counts(study.engine) == (1, 4, 1)


def test_board_edit_between_visibility_read_and_publish_conflicts(study, monkeypatch):
    from app.api.endpoints import report_publications as endpoint

    items = _document(study)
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
        "code": "precondition_failed", "current_record_revision": "4",
        "etag": f'"board:{BOARD}:4"',
    }
    assert _counts(study.engine) == (0, 0, 0)
    with Session(study.engine) as db:
        assert db.scalar(text("SELECT count(*) FROM command_receipts "
                              "WHERE operation = 'reports.publish'")) == 0
        assert db.scalar(text("SELECT count(*) FROM audit_logs "
                              "WHERE target_type = 'report_publication'")) == 0


@pytest.mark.parametrize("state", ["grid", "archived", "foreign", "absent"])
def test_publication_requires_a_visible_active_document_board(study, state):
    items = _document(study)
    etag = _place(study, items, mode="grid" if state == "grid" else "document")
    board_id = BOARD
    if state == "archived":
        archived = study.client.post(
            f"/api/boards/{BOARD}/archive",
            headers={"Idempotency-Key": str(uuid4()), "If-Match": etag},
        )
        assert archived.status_code == 200, archived.text
        etag = study.client.get(f"/api/boards/{BOARD}").headers["ETag"]
    elif state == "foreign":
        from app.db.seeds.workspaces import COMPANY_HISTORY_ID
        with Session(study.engine) as db:
            foreign = Board(id=uuid4(), workspace_id=COMPANY_HISTORY_ID,
                            title="Hidden", mode="document", state="active",
                            record_revision=1, item_count=0,
                            principal_id=DEVELOPER_USER_ID, principal_type="user",
                            actor_name="Developer", credential_kind="development")
            db.add(foreign)
            db.commit()
            board_id = foreign.id
    elif state == "absent":
        board_id = uuid4()
    refused = _publish(study, items, board=board_id, if_match=etag)
    expected = {"grid": (409, "publication_board_not_document"),
                "archived": (409, "board_archived"),
                "foreign": (404, "not_found"), "absent": (404, "not_found")}
    status, code = expected[state]
    assert refused.status_code == status, refused.text
    assert refused.json()["detail"] == {"code": code}
    assert _counts(study.engine) == (0, 0, 0)


@pytest.mark.parametrize("shape", ["repeated", "narrative"])
def test_valid_document_shapes_publish(study, shape):
    spec = _timeseries_spec(study) if shape == "repeated" else _markdown_spec()
    artifact, head = _artifact(study, spec)
    items = [_pin("first", artifact, head)]
    if shape == "repeated":
        items.append(_pin("second", artifact, head))
    _place(study, items)
    result = _published(study, items)
    manifest = _detail(study, result.json()["result"]["id"])["manifest"]
    assert len(manifest["items"]) == len(items)
    if shape == "narrative":
        assert manifest["evidence"]["runs"] == []


def test_publication_cursor_keeps_equal_timestamps(study, monkeypatch):
    from app.services import report_publication as service
    from sqlalchemy import literal

    moment = datetime(2026, 9, 7, tzinfo=timezone.utc)
    monkeypatch.setattr(service.func, "now", lambda: literal(moment))
    artifact, head = _artifact(study, _timeseries_spec(study))
    items = [_pin("chart", artifact, head)]
    _place(study, items)
    ids = {_published(study, items).json()["result"]["id"] for _ in range(2)}
    first = study.client.get("/api/report-publications", params={"limit": 1}).json()
    second = study.client.get("/api/report-publications", params={
        "limit": 1, "cursor": first["next_cursor"],
    }).json()
    assert {entry["id"] for page in (first, second) for entry in page["items"]} == ids
    assert second["next_cursor"] is None



def test_viewer_can_read_but_cannot_publish_an_edition(study):
    artifact, head = _artifact(study, _timeseries_spec(study))
    items = [_pin("chart", artifact, head)]
    _place(study, items)
    identity = _published(study, items).json()["result"]["id"]
    human = app.dependency_overrides[require_auth]()
    with Session(study.engine) as db:
        membership = db.scalar(select(WorkspaceMembership).where(
            WorkspaceMembership.user_id == human.id,
            WorkspaceMembership.workspace_id == DEVELOPMENT_SANDBOX_ID,
        ))
        membership.role_id = db.query(Role.id).filter_by(name="viewer").scalar()
        db.commit()
    assert study.client.get("/api/report-publications").status_code == 200
    assert study.client.get(f"/api/report-publications/{identity}").status_code == 200
    assert _publish(study, items).status_code == 403


def test_revoked_membership_after_route_authorization_prevents_publication(study, monkeypatch):
    from app.api.endpoints import report_publications as endpoint

    artifact, head = _artifact(study, _timeseries_spec(study))
    items = [_pin("chart", artifact, head)]
    _place(study, items)
    original = endpoint.execute_command

    def revoke_then_execute(*args, **kwargs):
        with Session(study.engine) as db:
            membership = db.scalar(select(WorkspaceMembership).where(
                WorkspaceMembership.user_id == DEVELOPER_USER_ID,
                WorkspaceMembership.workspace_id == DEVELOPMENT_SANDBOX_ID,
            ))
            membership.is_active = False
            db.commit()
        return original(*args, **kwargs)

    monkeypatch.setattr(endpoint, "execute_command", revoke_then_execute)
    refused = _publish(study, items)
    assert refused.status_code == 404, refused.text
    assert _counts(study.engine) == (0, 0, 0)


@pytest.mark.parametrize("archived_source", [False, True])
def test_stored_publication_exports_through_worker_and_download(study, archived_source):
    items = _document(study)
    _place(study, items)
    publication_id = UUID(_published(study, items).json()["result"]["id"])
    detail = study.client.get(f"/api/report-publications/{publication_id}")
    etag = detail.headers["ETag"]
    assert etag == f'"report_publication:{publication_id}:1"'
    if archived_source:
        with Session(study.engine) as db:
            db.get_one(Run, study.run_ids[0]).status = "archived"
            db.commit()
        archived = study.client.get(f"/api/report-publications/{publication_id}")
        assert archived.headers["ETag"] == etag
        assert archived.json()["publication"]["source_status"]["source_state"] == "unavailable"
        assert archived.json()["manifest"] == detail.json()["manifest"]
    register_worker(study.engine)
    queued = study.client.post(
        f"/api/report-publications/{publication_id}/exports",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": etag},
        json={"format": "html"},
    )
    assert queued.status_code == 202, queued.text
    export_id = UUID(queued.json()["result"]["id"])
    content = b"<!doctype html><p>Test-supplied worker output</p>"
    with Session(study.engine) as db:
        claim = _claim(db)
        assert claim.request_id == export_id
        manifest = load_manifest(db, claim)
        assert manifest.model_dump(mode="json") == detail.json()["manifest"]
        file_id = _attach(db, claim, manifest, content=content)
        assert bytes(db.get_one(ReportExportFile, file_id).content) == content
    status = study.client.get(f"/api/report-exports/{export_id}")
    assert status.json()["state"] == "succeeded"
    assert status.json()["output"]["sha256"] == hashlib.sha256(content).hexdigest()
    first = study.client.get(f"/api/report-exports/{export_id}/content")
    second = study.client.get(f"/api/report-exports/{export_id}/content")
    assert first.status_code == second.status_code == 200
    assert first.content == second.content == content
    assert first.headers["Content-Type"] == "text/html; charset=utf-8"
    assert first.headers["ETag"] == f'"{hashlib.sha256(content).hexdigest()}"'


def test_stored_export_loader_hides_foreign_and_missing_publications(study):
    items = _document(study)
    _place(study, items)
    publication_id = UUID(_published(study, items).json()["result"]["id"])
    with Session(study.engine) as db:
        assert load_publication_manifest(db, COMPANY_HISTORY_ID, publication_id) is None
        assert load_publication_manifest(db, DEVELOPMENT_SANDBOX_ID, uuid4()) is None
        assert load_publication_manifest(db, DEVELOPMENT_SANDBOX_ID, publication_id) is not None
    missing = study.client.post(
        f"/api/report-publications/{uuid4()}/exports",
        headers={"Idempotency-Key": str(uuid4())},
        json={"format": "html"},
    )
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "not_found"
    assert "etag" not in missing.json()["detail"]
    company_actor = Principal(
        id=COMPANY_SCIENTIST_USER_ID,
        display_name="Company scientist",
        principal_type="user",
        roles=["scientist"],
        active_workspace=WorkspaceAccess(
            id=COMPANY_HISTORY_ID, slug="company-history", name="Company", role="scientist"
        ),
    )
    app.dependency_overrides[require_auth] = lambda: company_actor
    foreign = study.client.post(
        f"/api/report-publications/{publication_id}/exports",
        headers={"Idempotency-Key": str(uuid4())},
        json={"format": "html"},
    )
    assert foreign.status_code == 404
    assert foreign.json()["detail"]["code"] == "not_found"
    assert "etag" not in foreign.json()["detail"]
