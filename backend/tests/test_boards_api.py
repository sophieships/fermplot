"""Board authoring: ordering, bindings, citation pins that only an explicit rebind moves."""

from datetime import datetime, timezone
from threading import Thread
from time import monotonic, sleep
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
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
    complete_materialization,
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
    """A board showing one chart with a narrative written against its evidence."""
    chart_id = _created_artifact(study, _timeseries_spec(study))
    evidence = _detail(study, chart_id)["head_materialization"]["id"]
    narrative_id = _created_artifact(study, _markdown_spec(evidence))
    created = _create_board(
        study,
        title="Weekly review",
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


def test_a_board_shows_items_in_order_with_their_evidence_or_refuses(series_study):
    board_id, chart_id, narrative_id, evidence = _cited_board(series_study)

    detail = _board_detail(series_study, board_id)
    assert detail["board"]["item_count"] == 2

    assert detail["board"]["template"] is None
    assert [item["item_key"] for item in detail["items"]] == ["chart", "narrative"]
    assert [item["position"] for item in detail["items"]] == [1, 2]
    chart, narrative = detail["items"]
    assert chart["artifact_id"] == str(chart_id)
    assert chart["kind"] == "timeseries:v1"
    assert chart["binding"] == "current"
    assert chart["materialization_id"] == evidence
    assert chart["caption"] == "Titer over time"
    assert chart["layout"] == {"width": "full", "page_break_before": False}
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

    with Session(series_study.engine) as db:
        chart = db.get_one(Artifact, chart_id)
        chart.head_materialization_id = None
        chart.record_revision += 1
        db.commit()

    response = series_study.client.get(f"/api/boards/{board_id}")
    assert response.status_code == 422, response.text
    assert response.json()["detail"] == {"code": "board_item_evidence_missing"}


def _refusal(answer):
    return answer.status_code, answer.json()["detail"]["code"]


def test_a_board_refuses_items_it_cannot_resolve_and_stays_unchanged(series_study, monkeypatch):
    study = series_study
    board_id, chart_id, narrative_id, evidence = _cited_board(study)

    def replace(*items):
        return _refusal(_put(study, board_id, {"title": "Weekly review", "items": list(items)}))

    unknown = {"evidence_item_key": "absent", "materialization_id": evidence}
    itself = {"evidence_item_key": "chart", "materialization_id": evidence}
    assert replace(_item("narrative", narrative_id, citations=[unknown])) == (
        422,
        "board_citation_evidence_unknown",
    )
    assert replace(_item("narrative", narrative_id)) == (422, "board_citation_mismatch")
    assert replace(_item("chart", chart_id, citations=[itself])) == (
        422,
        "board_citations_not_narrative",
    )
    narrative_head = _detail(study, narrative_id)["head_materialization"]["id"]
    foreign_pin = _item(
        "chart", chart_id, binding="pinned", pinned_materialization_id=narrative_head
    )
    assert replace(foreign_pin) == (404, "not_found")

    path = f"/api/boards/{board_id}"
    document = {"title": "Weekly review", "items": [_item("chart", chart_id)]}
    key = {"Idempotency-Key": str(uuid4())}
    missing = study.client.put(path, headers=key, json=document)
    assert _refusal(missing) == (428, "precondition_required")
    stale = _put(study, board_id, document, etag=f'"board:{board_id}:99"')
    assert _refusal(stale) == (412, "precondition_failed")
    keyless = study.client.post("/api/boards", json={"title": "No key"})
    assert _refusal(keyless) == (422, "idempotency_key_required")
    hidden = study.client.get(f"/api/boards/{uuid4()}")
    assert (hidden.status_code, hidden.json()["detail"]) == (404, {"code": "not_found"})
    malformed = _create_board(study, title="")
    assert malformed.status_code == 422, malformed.text
    assert malformed.json()["detail"] == {
        "code": "invalid_board_request",
        "message": "Check the request fields and try again.",
    }
    assert malformed.headers["Cache-Control"] == "private, no-store"

    archived_id = _created_artifact(study, _timeseries_spec(study))
    _archive_artifact(study, archived_id)
    archived = _item("archived", archived_id)
    for refused in (
        _create_board(study, title="New", items=[archived]),
        _put(study, board_id, {**document, "items": [*document["items"], archived]}),
    ):
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"] == {"code": "artifact_archived", "item_key": "archived"}

    with monkeypatch.context() as disabled:
        disabled.setenv("FEATURE_ARTIFACTS_ENABLED", "false")
        gated = _create_board(study, **document)
        assert gated.status_code == 404
        assert gated.json()["detail"]["capability"] == "artifacts"
        assert study.client.get("/api/boards").status_code == 200

    assert _board_detail(study, board_id)["board"]["record_revision"] == 1
    with Session(study.engine) as db:
        assert db.query(Board).count() == 1


def test_a_board_keeps_narratives_ahead_of_their_evidence_through_revisions(artifact_study):
    study = artifact_study
    chart_id = _created_artifact(study, _timeseries_spec(study))
    kpi_id = _created_artifact(study, _kpi_spec(study))
    chart_evidence = _detail(study, chart_id)["head_materialization"]["id"]
    kpi = _detail(study, kpi_id)
    kpi_evidence = kpi["head_materialization"]["id"]
    both_id = _created_artifact(
        study, _narrative_over(("Fig 1", chart_evidence), ("Fig 2", kpi_evidence))
    )
    cites_chart = {"evidence_item_key": "chart", "materialization_id": chart_evidence}
    cites_kpi = {"evidence_item_key": "indicator", "materialization_id": kpi_evidence}
    items = [
        _item("narrative", both_id, citations=[cites_chart, cites_kpi]),
        _item("chart", chart_id),
        _item("indicator", kpi_id),
    ]
    created = _create_board(study, title="Weekly review", items=items)
    assert created.status_code == 201, created.text
    board_id = UUID(created.json()["result"]["id"])

    def placed():
        detail = _board_detail(study, board_id)
        assert detail["board"]["item_count"] == len(detail["items"])
        return {
            item["item_key"]: [
                (citation["evidence_item_key"], citation["materialization_id"])
                for citation in item["citations"]
            ]
            for item in detail["items"]
        }

    cited = [("chart", chart_evidence), ("indicator", kpi_evidence)]
    assert list(placed().items()) == [("narrative", cited), ("chart", []), ("indicator", [])]

    summary_id = _created_artifact(study, _narrative_over(("Fig 2", kpi_evidence)))
    items.insert(2, _item("summary", summary_id, citations=[cites_kpi]))
    revised = _put(study, board_id, {"title": "Weekly review", "items": items})
    assert revised.status_code == 200, revised.text
    assert list(placed()) == ["narrative", "chart", "summary", "indicator"]
    assert _board_detail(study, board_id)["items"][2]["citations"] == [
        {
            "evidence_item_key": "indicator",
            "artifact_id": str(kpi_id),
            "version_id": kpi["head_version"]["id"],
            "materialization_id": kpi_evidence,
            "payload_hash": kpi["head_materialization"]["payload_hash"],
            "state": "current",
        }
    ]

    def evidence_rows():
        with Session(study.engine) as db:
            return (
                db.query(ArtifactMaterialization).count(),
                db.query(ArtifactDependency).count(),
            )

    before = evidence_rows()
    removed = _put(study, board_id, {"title": "One panel", "items": [_item("chart", chart_id)]})
    assert removed.status_code == 200, removed.text
    assert placed() == {"chart": []}
    assert _board_detail(study, board_id)["board"]["record_revision"] == 3
    assert _detail(study, kpi_id)["artifact"]["state"] == "active"
    assert evidence_rows() == before
    with Session(study.engine) as db:
        assert db.query(BoardItem).filter_by(board_id=board_id).count() == 1


def test_a_board_is_created_once_or_not_at_all_and_archiving_freezes_it(series_study, monkeypatch):
    from app.services import boards as service

    study = series_study
    chart_id = _created_artifact(study, _timeseries_spec(study))
    body = {"title": "Once", "items": [_item("chart", chart_id)]}

    def counts():
        with Session(study.engine) as db:
            return tuple(db.query(model).count() for model in (Board, BoardItem, BoardCitation))

    with monkeypatch.context() as patched:
        patched.setattr(service, "log_event", Mock(side_effect=RuntimeError("audit write failed")))
        with pytest.raises(RuntimeError, match="audit write failed"):
            _create_board(study, **body)
    assert counts() == (0, 0, 0)

    key = {"Idempotency-Key": f"board-{uuid4()}"}
    first = study.client.post("/api/boards", headers=key, json=body)
    assert first.status_code == 201, first.text
    replay = study.client.post("/api/boards", headers=key, json=body)
    assert replay.status_code == 201, replay.text
    assert replay.headers["Command-Replayed"] == "true"
    assert replay.json()["result"]["id"] == first.json()["result"]["id"]
    assert counts() == (1, 1, 0)

    board_id = first.json()["result"]["id"]
    before = _etag(study, board_id)
    _archive(study, board_id)
    detail = _board_detail(study, board_id)
    assert detail["board"]["state"] == "archived"
    assert [item["item_key"] for item in detail["items"]] == ["chart"]
    for etag in (None, before):
        refused = _put(study, board_id, {**body, "title": "After"}, etag=etag)
        assert _refusal(refused) == (409, "board_archived")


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
    )
    complete_materialization(series_study, refreshed)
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
        items=[_item("chart", chart_id, binding="pinned", pinned_materialization_id=pinned)],
    )
    assert created.status_code == 201, created.text
    board_id = created.json()["result"]["id"]

    versioned = series_study.client.post(
        f"/api/artifacts/{chart_id}/versions",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": series_study.etag(chart_id)},
        json={"spec": _timeseries_spec(series_study, point_budget=4)},
    )
    complete_materialization(series_study, versioned)
    item = _board_detail(series_study, board_id)["items"][0]
    assert item["materialization_id"] == pinned
    assert item["freshness"]["definition_state"] == "older_version"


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
                {"title": "Loser", "items": [_item("chart", chart_id)]},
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
        id, workspace_id, title, item_count, created_at,
        principal_id, principal_type, actor_name, credential_kind
    ) VALUES (
        :id, :workspace_id, :title, 0, :created_at,
        :principal_id, 'user', 'Synthetic author', 'development'
    )
    """
)


def test_the_board_listing_searches_and_keeps_tied_rows(series_study):
    for title in ("FP-510 Methanol %_| review", "FP-510 Methanol AB| review", "Methanol %_| notes"):
        created = _create_board(series_study, title=title, items=[])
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
        "/api/boards", headers={"Idempotency-Key": str(uuid4())}, json={"title": ""}
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == {
        "code": "invalid_board_request",
        "message": "Check the request fields and try again.",
    }
    assert refused.headers["Cache-Control"] == "private, no-store"

    # Boards tied on ``created_at`` are separated by their identity, not dropped.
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
