"""Board authoring: ordering, bindings, citation pins that only an explicit rebind moves."""

from datetime import datetime, timezone
from threading import Thread
from time import monotonic, sleep
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    Artifact,
    ArtifactDependency,
    ArtifactMaterialization,
    Board,
    BoardCitation,
    BoardItem,
)
from app.services.run_data_revisions import bump_run_data_revisions
from tests.artifact_fixtures import (
    _archive_artifact,
    _created_artifact,
    _detail,
    _kpi_spec,
    _markdown_spec,
    _timeseries_spec,
)
from tests.artifact_fixtures import (
    artifact_study as artifact_study,
)
from tests.artifact_fixtures import (
    series_study as series_study,
)

pytestmark = pytest.mark.integration


def _create_board(study, **body):
    return study.client.post("/api/boards", headers={"Idempotency-Key": str(uuid4())}, json=body)


def _board_detail(study, board_id):
    read = study.client.get(f"/api/boards/{board_id}")
    assert read.status_code == 200, read.text
    return read.json()


def _etag(study, board_id):
    return study.client.get(f"/api/boards/{board_id}").headers["ETag"]


def _put(study, board_id, body, *, etag=None):
    return study.client.put(
        f"/api/boards/{board_id}",
        headers={
            "Idempotency-Key": str(uuid4()),
            "If-Match": etag or _etag(study, board_id),
        },
        json=body,
    )


def _archive(study, board_id):
    archived = study.client.post(
        f"/api/boards/{board_id}/archive",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": _etag(study, board_id)},
    )
    assert archived.status_code == 200, archived.text


def _item(item_key, artifact_id, **overrides):
    return {"item_key": item_key, "artifact_id": str(artifact_id), **overrides}


def _cited_board(study):
    """A document board showing one chart with a narrative written against its evidence."""
    chart_id = _created_artifact(study, _timeseries_spec(study))
    evidence = _detail(study, chart_id)["head_materialization"]["id"]
    narrative_id = _created_artifact(study, _markdown_spec(evidence))
    created = _create_board(
        study,
        title="Weekly review",
        mode="document",
        items=[
            _item("chart", chart_id, caption="Titer over time"),
            _item(
                "narrative",
                narrative_id,
                citations=[{"evidence_item_key": "chart", "materialization_id": evidence}],
            ),
        ],
    )
    assert created.status_code == 201, created.text
    return UUID(created.json()["result"]["id"]), chart_id, narrative_id, evidence


def test_a_board_places_items_in_order_with_their_evidence_and_citations(series_study):
    board_id, chart_id, narrative_id, evidence = _cited_board(series_study)

    detail = _board_detail(series_study, board_id)
    assert detail["board"]["item_count"] == 2
    assert detail["board"]["mode"] == "document"
    assert detail["board"]["template"] is None
    assert [item["item_key"] for item in detail["items"]] == ["chart", "narrative"]
    assert [item["position"] for item in detail["items"]] == [1, 2]
    chart, narrative = detail["items"]
    assert chart["artifact_id"] == str(chart_id)
    assert chart["kind"] == "timeseries:v1"
    assert chart["binding"] == "current"
    assert chart["materialization_id"] == evidence
    assert chart["caption"] == "Titer over time"
    assert chart["layout"] == {"column_span": 12, "row_span": 1}
    assert chart["origin"] == "manual"
    assert chart["authorship"] == "human"
    assert chart["freshness"]["data_state"] == "fresh"
    assert narrative["citations"] == [
        {
            "evidence_item_key": "chart",
            "artifact_id": str(chart_id),
            "version_id": _detail(series_study, chart_id)["head_version"]["id"],
            "materialization_id": evidence,
            "payload_hash": _detail(series_study, chart_id)["head_materialization"]["payload_hash"],
            "state": "current",
        }
    ]
    listed = series_study.client.get("/api/boards")
    assert listed.status_code == 200, listed.text
    assert listed.headers["Cache-Control"] == "private, no-store"
    assert [board["id"] for board in listed.json()["items"]] == [str(board_id)]


def test_a_current_board_item_without_evidence_is_refused(series_study):
    board_id, chart_id, _, _ = _cited_board(series_study)
    with Session(series_study.engine) as db:
        chart = db.get_one(Artifact, chart_id)
        chart.head_materialization_id = None
        chart.record_revision += 1
        db.commit()

    response = series_study.client.get(f"/api/boards/{board_id}")
    assert response.status_code == 422, response.text
    assert response.json()["detail"] == {"code": "board_item_evidence_missing"}


def test_refreshing_a_chart_never_moves_a_citation_until_an_explicit_rebind(series_study):
    board_id, chart_id, narrative_id, evidence = _cited_board(series_study)
    with Session(series_study.engine) as db:
        bump_run_data_revisions(
            db, workspace_id=DEVELOPMENT_SANDBOX_ID, run_ids=[series_study.run_ids[0]]
        )
        db.commit()

    stale = _board_detail(series_study, board_id)
    assert stale["items"][0]["freshness"]["data_state"] == "stale"
    assert stale["items"][1]["citations"][0]["state"] == "current"

    refreshed = series_study.client.post(
        f"/api/artifacts/{chart_id}/refresh",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": series_study.etag(chart_id)},
        json={"preparation": "inline"},
    )
    assert refreshed.status_code == 200, refreshed.text
    current = _detail(series_study, chart_id)["head_materialization"]["id"]
    assert current != evidence

    moved = _board_detail(series_study, board_id)
    assert moved["items"][0]["materialization_id"] == current
    assert moved["items"][0]["freshness"]["data_state"] == "fresh"
    citation = moved["items"][1]["citations"][0]
    assert citation["materialization_id"] == evidence
    assert citation["state"] == "older"
    saved = _detail(series_study, narrative_id)["head_materialization"]["payload"]
    assert [entry["materialization_id"] for entry in saved["citations"]] == [evidence]

    reordered = _put(
        series_study,
        board_id,
        {
            "title": "Weekly review",
            "mode": "document",
            "items": [
                _item(
                    "narrative",
                    narrative_id,
                    citations=[{"evidence_item_key": "chart", "materialization_id": evidence}],
                ),
                _item("chart", chart_id),
            ],
        },
    )
    assert reordered.status_code == 200, reordered.text
    unmoved = _board_detail(series_study, board_id)
    assert [item["item_key"] for item in unmoved["items"]] == ["narrative", "chart"]
    assert unmoved["items"][0]["citations"][0]["materialization_id"] == evidence
    assert unmoved["items"][0]["citations"][0]["state"] == "older"

    rebound_narrative = series_study.client.post(
        f"/api/artifacts/{narrative_id}/versions",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": series_study.etag(narrative_id)},
        json={"spec": _markdown_spec(current)},
    )
    assert rebound_narrative.status_code == 200, rebound_narrative.text
    kept = _put(
        series_study,
        board_id,
        {
            "title": "Weekly review",
            "mode": "document",
            "items": [
                _item(
                    "narrative",
                    narrative_id,
                    citations=[{"evidence_item_key": "chart", "materialization_id": evidence}],
                ),
                _item("chart", chart_id),
            ],
        },
    )
    assert kept.status_code == 422, kept.text
    assert kept.json()["detail"]["code"] == "board_citation_mismatch"

    rebound = _put(
        series_study,
        board_id,
        {
            "title": "Weekly review",
            "mode": "document",
            "items": [
                _item(
                    "narrative",
                    narrative_id,
                    citations=[{"evidence_item_key": "chart", "materialization_id": current}],
                ),
                _item("chart", chart_id),
            ],
        },
    )
    assert rebound.status_code == 200, rebound.text
    after = _board_detail(series_study, board_id)
    assert after["items"][0]["citations"][0]["materialization_id"] == current
    assert after["items"][0]["citations"][0]["state"] == "current"


def test_a_pinned_item_keeps_its_evidence_when_the_artifact_moves(series_study):
    chart_id = _created_artifact(series_study, _timeseries_spec(series_study))
    pinned = _detail(series_study, chart_id)["head_materialization"]["id"]
    created = _create_board(
        series_study,
        title="Frozen",
        mode="grid",
        items=[_item("chart", chart_id, binding="pinned", pinned_materialization_id=pinned)],
    )
    assert created.status_code == 201, created.text
    board_id = created.json()["result"]["id"]

    versioned = series_study.client.post(
        f"/api/artifacts/{chart_id}/versions",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": series_study.etag(chart_id)},
        json={"spec": _timeseries_spec(series_study, point_budget=4)},
    )
    assert versioned.status_code == 200, versioned.text
    item = _board_detail(series_study, board_id)["items"][0]
    assert item["materialization_id"] == pinned
    assert item["freshness"]["definition_state"] == "older_version"


def test_removing_an_item_keeps_its_artifact_and_every_prior_dependency(artifact_study):
    chart_id = _created_artifact(artifact_study, _timeseries_spec(artifact_study))
    kpi_id = _created_artifact(artifact_study, _kpi_spec(artifact_study))
    created = _create_board(
        artifact_study,
        title="Two panels",
        mode="grid",
        items=[_item("chart", chart_id), _item("kpi", kpi_id)],
    )
    assert created.status_code == 201, created.text
    board_id = created.json()["result"]["id"]
    with Session(artifact_study.engine) as db:
        before = (
            db.query(ArtifactMaterialization).count(),
            db.query(ArtifactDependency).count(),
        )

    removed = _put(
        artifact_study,
        board_id,
        {"title": "One panel", "mode": "grid", "items": [_item("chart", chart_id)]},
    )
    assert removed.status_code == 200, removed.text
    detail = _board_detail(artifact_study, board_id)
    assert [item["item_key"] for item in detail["items"]] == ["chart"]
    assert detail["board"]["item_count"] == 1
    assert detail["board"]["record_revision"] == 2
    assert _detail(artifact_study, kpi_id)["artifact"]["state"] == "active"
    with Session(artifact_study.engine) as db:
        assert (
            db.query(ArtifactMaterialization).count(),
            db.query(ArtifactDependency).count(),
        ) == before
        assert db.query(BoardItem).filter_by(board_id=UUID(board_id)).count() == 1


def test_a_board_refuses_a_citation_it_cannot_resolve_on_its_own_items(series_study):
    board_id, chart_id, narrative_id, evidence = _cited_board(series_study)
    document = {"title": "Weekly review", "mode": "document"}

    unknown = _put(
        series_study,
        board_id,
        {
            **document,
            "items": [
                _item(
                    "narrative",
                    narrative_id,
                    citations=[{"evidence_item_key": "absent", "materialization_id": evidence}],
                )
            ],
        },
    )
    assert unknown.status_code == 422, unknown.text
    assert unknown.json()["detail"]["code"] == "board_citation_evidence_unknown"

    dropped = _put(
        series_study,
        board_id,
        {**document, "items": [_item("narrative", narrative_id)]},
    )
    assert dropped.status_code == 422, dropped.text
    assert dropped.json()["detail"]["code"] == "board_citation_mismatch"

    misplaced = _put(
        series_study,
        board_id,
        {
            **document,
            "items": [
                _item(
                    "chart",
                    chart_id,
                    citations=[{"evidence_item_key": "chart", "materialization_id": evidence}],
                )
            ],
        },
    )
    assert misplaced.status_code == 422, misplaced.text
    assert misplaced.json()["detail"]["code"] == "board_citations_not_narrative"

    foreign = _create_board(
        series_study,
        title="Foreign pin",
        mode="grid",
        items=[
            _item(
                "chart",
                chart_id,
                binding="pinned",
                pinned_materialization_id=str(
                    _detail(series_study, narrative_id)["head_materialization"]["id"]
                ),
            )
        ],
    )
    assert foreign.status_code == 404, foreign.text
    assert foreign.json()["detail"] == {"code": "not_found"}
    assert _board_detail(series_study, board_id)["board"]["record_revision"] == 1


def test_board_commands_require_the_current_revision_and_one_key(series_study):
    board_id, chart_id, _narrative_id, _evidence = _cited_board(series_study)
    document = {"title": "Weekly review", "mode": "grid", "items": [_item("chart", chart_id)]}

    missing = series_study.client.put(
        f"/api/boards/{board_id}",
        headers={"Idempotency-Key": str(uuid4())},
        json=document,
    )
    assert missing.status_code == 428
    assert missing.json()["detail"]["code"] == "precondition_required"

    stale = _put(series_study, board_id, document, etag=f'"board:{board_id}:99"')
    assert stale.status_code == 412
    assert stale.json()["detail"]["code"] == "precondition_failed"

    keyless = series_study.client.post("/api/boards", json={"title": "No key", "mode": "grid"})
    assert keyless.status_code == 422
    assert keyless.json()["detail"]["code"] == "idempotency_key_required"

    unknown = uuid4()
    hidden = series_study.client.get(f"/api/boards/{unknown}")
    assert hidden.status_code == 404
    assert hidden.json()["detail"] == {"code": "not_found"}
    assert str(unknown) not in hidden.text


def test_one_repeated_key_creates_one_board_and_archiving_freezes_it(series_study):
    chart_id = _created_artifact(series_study, _timeseries_spec(series_study))
    key = f"board-{uuid4()}"
    body = {"title": "Once", "mode": "grid", "items": [_item("chart", chart_id)]}
    first = series_study.client.post("/api/boards", headers={"Idempotency-Key": key}, json=body)
    assert first.status_code == 201, first.text
    replay = series_study.client.post("/api/boards", headers={"Idempotency-Key": key}, json=body)
    assert replay.status_code == 201, replay.text
    assert replay.headers["Command-Replayed"] == "true"
    assert replay.json()["result"]["id"] == first.json()["result"]["id"]
    with Session(series_study.engine) as db:
        assert db.query(Board).count() == 1
        assert db.query(BoardItem).count() == 1

    board_id = first.json()["result"]["id"]
    before = _etag(series_study, board_id)
    _archive(series_study, board_id)
    detail = _board_detail(series_study, board_id)
    assert detail["board"]["state"] == "archived"
    assert [item["item_key"] for item in detail["items"]] == ["chart"]
    for etag in (None, before):
        refused = _put(series_study, board_id, {**body, "title": "After"}, etag=etag)
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"]["code"] == "board_archived"


def test_board_commands_are_unavailable_while_the_capability_is_disabled(series_study, monkeypatch):
    chart_id = _created_artifact(series_study, _timeseries_spec(series_study))
    monkeypatch.setenv("FEATURE_ARTIFACTS_ENABLED", "false")
    refused = _create_board(
        series_study, title="Gated", mode="grid", items=[_item("chart", chart_id)]
    )
    assert refused.status_code == 404
    assert refused.json()["detail"]["capability"] == "artifacts"
    assert series_study.client.get("/api/boards").status_code == 200


def test_a_strict_audit_failure_rolls_the_whole_board_back(series_study, monkeypatch):
    from app.services import boards as service

    chart_id = _created_artifact(series_study, _timeseries_spec(series_study))

    def refuse(*args, **kwargs):
        raise RuntimeError("audit write failed")

    monkeypatch.setattr(service, "log_event", refuse)
    with pytest.raises(RuntimeError):
        _create_board(
            series_study, title="Rolled back", mode="grid", items=[_item("chart", chart_id)]
        )
    monkeypatch.undo()
    with Session(series_study.engine) as db:
        assert db.query(Board).count() == 0
        assert db.query(BoardItem).count() == 0
        assert db.scalar(select(BoardCitation.id)) is None


def _await_blocked_writer(engine):
    """Wait until the competing command is blocked on the board row this test holds."""
    deadline = monotonic() + 30
    with engine.connect() as watcher:
        while monotonic() < deadline:
            blocked = watcher.execute(
                text(
                    "SELECT count(*) FROM pg_stat_activity"
                    " WHERE datname = current_database() AND state = 'active'"
                    " AND wait_event_type = 'Lock'"
                )
            ).scalar()
            watcher.rollback()
            if blocked:
                return
            sleep(0.02)
    raise AssertionError("the competing command never reached the board row")


def test_a_concurrent_edit_under_another_key_fails_its_precondition(series_study):
    board_id, chart_id, _narrative_id, _evidence = _cited_board(series_study)
    stale = _etag(series_study, board_id)
    refused: list = []
    edit = Thread(
        target=lambda: refused.append(
            _put(
                series_study,
                board_id,
                {"title": "Loser", "mode": "grid", "items": [_item("chart", chart_id)]},
                etag=stale,
            )
        )
    )
    with Session(series_study.engine) as winner:
        winner.execute(
            text(
                "UPDATE boards SET title = 'Winner',"
                " record_revision = record_revision + 1 WHERE id = :id"
            ),
            {"id": board_id},
        )
        winner.flush()
        edit.start()
        try:
            _await_blocked_writer(series_study.engine)
            winner.commit()
        finally:
            edit.join(60)

    assert refused[0].status_code == 412, refused[0].text
    assert refused[0].json()["detail"] == {
        "code": "precondition_failed",
        "current_record_revision": "2",
        "etag": f'"board:{board_id}:2"',
    }
    detail = _board_detail(series_study, board_id)
    assert detail["board"]["title"] == "Winner"
    assert [item["item_key"] for item in detail["items"]] == ["chart", "narrative"]


def _labelled_narrative_spec(materialization_id, label):
    return {
        "kind": "markdown:v1",
        "title": "Interpretation",
        "blocks": [
            {
                "type": "paragraph",
                "content": [
                    {"type": "text", "value": "The two panels disagree."},
                    {
                        "type": "citation",
                        "materialization_id": str(materialization_id),
                        "label": label,
                    },
                ],
            }
        ],
    }


def test_two_items_sharing_one_artifact_are_told_apart_by_the_citation_label(series_study):
    chart_id = _created_artifact(series_study, _timeseries_spec(series_study))
    evidence = _detail(series_study, chart_id)["head_materialization"]["id"]
    narrative_id = _created_artifact(series_study, _labelled_narrative_spec(evidence, "left"))
    document = {
        "title": "Two panels",
        "mode": "document",
        "items": [
            _item("left", chart_id),
            _item("right", chart_id),
            _item(
                "narrative",
                narrative_id,
                citations=[{"evidence_item_key": "right", "materialization_id": evidence}],
            ),
        ],
    }

    mislabelled = _create_board(series_study, **document)
    assert mislabelled.status_code == 422, mislabelled.text
    assert mislabelled.json()["detail"]["code"] == "board_citation_label_mismatch"
    with Session(series_study.engine) as db:
        assert db.query(Board).count() == 0

    document["items"][2]["citations"][0]["evidence_item_key"] = "left"
    created = _create_board(series_study, **document)
    assert created.status_code == 201, created.text
    detail = _board_detail(series_study, UUID(created.json()["result"]["id"]))
    assert [item["item_key"] for item in detail["items"]] == ["left", "right", "narrative"]
    assert [citation["evidence_item_key"] for citation in detail["items"][2]["citations"]] == [
        "left"
    ]


_INSERT_BARE_BOARD = text(
    """
    INSERT INTO boards (
        id, workspace_id, title, mode, item_count, created_at,
        principal_id, principal_type, actor_name, credential_kind
    ) VALUES (
        :id, :workspace_id, :title, 'grid', 0, :created_at,
        :principal_id, 'user', 'Synthetic author', 'development'
    )
    """
)


def test_a_board_listing_cursor_keeps_the_rows_that_share_its_timestamp(series_study):
    """Boards tied on ``created_at`` are separated by their identity, not dropped."""
    moment = datetime(2099, 1, 1, tzinfo=timezone.utc)
    identities = sorted(uuid4() for _ in range(3))
    with Session(series_study.engine) as db:
        for index, identity in enumerate(identities):
            db.execute(
                _INSERT_BARE_BOARD,
                {
                    "id": identity,
                    "workspace_id": DEVELOPMENT_SANDBOX_ID,
                    "title": f"Tied board {index}",
                    "created_at": moment,
                    "principal_id": DEVELOPER_USER_ID,
                },
            )
        db.commit()

    seen, cursor = [], None
    for _ in range(3):
        params = {"limit": 2, **({"cursor": cursor} if cursor else {})}
        page = series_study.client.get("/api/boards", params=params)
        assert page.status_code == 200, page.text
        body = page.json()
        seen.extend(item["id"] for item in body["items"])
        cursor = body["next_cursor"]
        if cursor is None:
            break
    assert [str(identity) for identity in reversed(identities)] == [
        item for item in seen if UUID(item) in set(identities)
    ]


def test_board_search_matches_literal_titles_and_scopes_the_cursor(series_study):
    for title in ("FP-510 Methanol %_| review", "FP-510 Methanol AB| review", "Methanol %_| notes"):
        created = _create_board(series_study, title=title, mode="grid", items=[])
        assert created.status_code == 201, created.text

    params = {"search": "mEtHaNoL %_|", "state": "active", "limit": 1}
    first = series_study.client.get("/api/boards", params=params)
    assert first.status_code == 200, first.text
    assert [item["title"] for item in first.json()["items"]] == ["Methanol %_| notes"]
    cursor = first.json()["next_cursor"]
    assert cursor
    second = series_study.client.get("/api/boards", params={**params, "cursor": cursor})
    assert second.status_code == 200, second.text
    assert [item["title"] for item in second.json()["items"]] == ["FP-510 Methanol %_| review"]
    assert second.json()["next_cursor"] is None
    wrong_search = series_study.client.get(
        "/api/boards", params={**params, "search": "methane", "cursor": cursor}
    )
    assert wrong_search.status_code == 422
    assert wrong_search.json()["detail"]["code"] == "invalid_cursor"


def test_a_malformed_board_request_is_refused_privately_and_unstored(series_study):
    """Every refusal this router answers is private and unstored, validation included."""
    refused = series_study.client.post(
        "/api/boards", headers={"Idempotency-Key": str(uuid4())}, json={"title": "No mode"}
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == {"code": "invalid_board_request"}
    assert refused.headers["Cache-Control"] == "private, no-store"


def _narrative_over(*evidence):
    """A narrative citing several materializations, each under its own label."""
    return {
        "kind": "markdown:v1",
        "title": "Interpretation",
        "blocks": [
            {
                "type": "paragraph",
                "content": [
                    {"type": "text", "value": "Both readings agree."},
                    *[
                        {
                            "type": "citation",
                            "materialization_id": str(materialization_id),
                            "label": label,
                        }
                        for label, materialization_id in evidence
                    ],
                ],
            }
        ],
    }


def test_a_narrative_placed_first_cites_evidence_placed_after_it(artifact_study):
    chart_id = _created_artifact(artifact_study, _timeseries_spec(artifact_study))
    indicator_id = _created_artifact(artifact_study, _kpi_spec(artifact_study))
    chart_evidence = _detail(artifact_study, chart_id)["head_materialization"]["id"]
    indicator_evidence = _detail(artifact_study, indicator_id)["head_materialization"]["id"]
    narrative_id = _created_artifact(
        artifact_study, _narrative_over(("Fig 1", chart_evidence), ("Fig 2", indicator_evidence))
    )

    created = _create_board(
        artifact_study,
        title="Weekly review",
        mode="document",
        items=[
            _item(
                "narrative",
                narrative_id,
                citations=[
                    {"evidence_item_key": "chart", "materialization_id": chart_evidence},
                    {
                        "evidence_item_key": "indicator",
                        "materialization_id": indicator_evidence,
                    },
                ],
            ),
            _item("chart", chart_id),
            _item("indicator", indicator_id),
        ],
    )

    assert created.status_code == 201, created.text
    detail = _board_detail(artifact_study, UUID(created.json()["result"]["id"]))
    assert [item["item_key"] for item in detail["items"]] == ["narrative", "chart", "indicator"]
    assert [
        (citation["evidence_item_key"], citation["materialization_id"])
        for citation in detail["items"][0]["citations"]
    ] == [("chart", chart_evidence), ("indicator", indicator_evidence)]


def test_one_revision_adds_a_narrative_ahead_of_the_evidence_it_cites(artifact_study):
    board_id, chart_id, narrative_id, evidence = _cited_board(artifact_study)
    indicator_id = _created_artifact(artifact_study, _kpi_spec(artifact_study))
    indicator_evidence = _detail(artifact_study, indicator_id)["head_materialization"]["id"]
    second_narrative = _created_artifact(
        artifact_study, _narrative_over(("Fig 2", indicator_evidence))
    )

    revised = _put(
        artifact_study,
        board_id,
        {
            "title": "Weekly review",
            "mode": "document",
            "items": [
                _item("chart", chart_id),
                _item(
                    "narrative",
                    narrative_id,
                    citations=[{"evidence_item_key": "chart", "materialization_id": evidence}],
                ),
                _item(
                    "summary",
                    second_narrative,
                    citations=[
                        {
                            "evidence_item_key": "indicator",
                            "materialization_id": indicator_evidence,
                        }
                    ],
                ),
                _item("indicator", indicator_id),
            ],
        },
    )

    assert revised.status_code == 200, revised.text
    detail = _board_detail(artifact_study, board_id)
    assert [item["item_key"] for item in detail["items"]] == [
        "chart",
        "narrative",
        "summary",
        "indicator",
    ]
    assert detail["items"][2]["citations"] == [
        {
            "evidence_item_key": "indicator",
            "artifact_id": str(indicator_id),
            "version_id": _detail(artifact_study, indicator_id)["head_version"]["id"],
            "materialization_id": indicator_evidence,
            "payload_hash": _detail(artifact_study, indicator_id)["head_materialization"][
                "payload_hash"
            ],
            "state": "current",
        }
    ]


def test_a_board_refuses_to_place_an_archived_artifact_and_names_the_item(series_study):
    chart_id = _created_artifact(series_study, _timeseries_spec(series_study))
    kept_id = _created_artifact(series_study, _timeseries_spec(series_study))
    created = _create_board(
        series_study, title="Review", mode="grid", items=[_item("kept", kept_id)]
    )
    assert created.status_code == 201, created.text
    board_id = created.json()["result"]["id"]
    _archive_artifact(series_study, chart_id)
    etag = _etag(series_study, board_id)

    refused_create = _create_board(
        series_study, title="New", mode="grid", items=[_item("chart", chart_id)]
    )
    refused_put = _put(
        series_study,
        board_id,
        {
            "title": "Review",
            "mode": "grid",
            "items": [_item("kept", kept_id), _item("chart", chart_id)],
        },
    )

    for refused in (refused_create, refused_put):
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"] == {"code": "artifact_archived", "item_key": "chart"}
    assert _etag(series_study, board_id) == etag
    assert [item["item_key"] for item in _board_detail(series_study, board_id)["items"]] == ["kept"]
    with Session(series_study.engine) as db:
        assert db.query(Board).count() == 1
