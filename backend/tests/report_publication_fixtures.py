"""Shared report publication fixtures for integration suites."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import (
    DEVELOPER_USER_ID,
    DEVELOPMENT_SANDBOX_ID,
)
from app.models.domain import Board
from tests.artifact_fixtures import (
    ARTIFACT_STUDY,
    _created_artifact,
    _detail,
    _kpi_spec,
    _markdown_spec,
    _table_spec,
    _timeseries_spec,
    bench_study,
    starts_from_default_study,
)
from tests.database_snapshots import StartingState, restored

BOARD = UUID("7d5b2a1c-4e3f-4a6b-9c8d-1e2f3a4b5c6d")


def _add_board(engine):
    with Session(engine) as db:
        db.add(
            Board(
                id=BOARD,
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                title="Titer study",
                state="active",
                record_revision=2,
                item_count=0,
                principal_id=DEVELOPER_USER_ID,
                principal_type="user",
                actor_name="Developer",
                credential_kind="development",
            )
        )
        db.commit()


def _publication_state(bench, built):
    _add_board(bench.engine)
    return built


def _items_state(bench, built):
    return built | {"items": _document(bench_study(bench, built))}


PUBLICATION = StartingState(("publication",), _publication_state, parent=ARTIFACT_STUDY)
PUBLICATION_ITEMS = StartingState(("publication items",), _items_state, parent=PUBLICATION)


@pytest.fixture
@starts_from_default_study(PUBLICATION)
def study(artifact_study, monkeypatch, request):
    monkeypatch.setenv("FEATURE_REPORTS_ENABLED", "true")
    if restored(request, PUBLICATION) is None:
        _add_board(artifact_study.engine)
    return artifact_study


@pytest.fixture
@starts_from_default_study(PUBLICATION_ITEMS)
def items(study, request):
    """Return pins of a current chart, table, KPI and cited narrative, not yet on the board."""
    snapshot = restored(request, PUBLICATION_ITEMS)
    return _document(study) if snapshot is None else snapshot.built["items"]


def _artifact(study, spec):
    detail = _detail(study, _created_artifact(study, spec))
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


def _place(study, items, *, title="Titer study", binding="pinned"):
    body = {
        "title": title,
        "items": [
            {
                "item_key": item["item_key"],
                "artifact_id": item["artifact_id"],
                "binding": binding,
                "pinned_materialization_id": item["materialization_id"]
                if binding == "pinned"
                else None,
                "caption": item.get("caption"),
                "citations": item.get("citations", []),
            }
            for item in items
        ],
    }
    response = study.client.put(
        f"/api/boards/{BOARD}",
        json=body,
        headers={
            "Idempotency-Key": str(uuid4()),
            "If-Match": study.client.get(f"/api/boards/{BOARD}").headers["ETag"],
        },
    )
    assert response.status_code == 200, response.text
    return study.client.get(f"/api/boards/{BOARD}").headers["ETag"]


def _publish(study, items, *, board=BOARD, key=None, if_match=None, title="Titer study"):
    headers = {"Idempotency-Key": key or str(uuid4())}
    headers["If-Match"] = (
        study.client.get(f"/api/boards/{board}").headers["ETag"] if if_match is None else if_match
    )
    return study.client.post(
        f"/api/boards/{board}/publish",
        headers=headers,
        json={"title": title, "items": items, "acknowledgements": ACKNOWLEDGED},
    )


def _published(study, items, **kwargs):
    answer = _publish(study, items, **kwargs)
    assert answer.status_code == 201, answer.text
    return answer


def _chart_board(study, chart, captured):
    """Put a chart on a new board, pinned to this result, and return the board id."""
    board = study.client.post(
        "/api/boards",
        headers={"Idempotency-Key": str(uuid4())},
        json={
            "title": "Titer study",
            "items": [
                {
                    "item_key": "chart",
                    "artifact_id": chart["id"],
                    "binding": "pinned",
                    "pinned_materialization_id": captured["id"],
                }
            ],
        },
    )
    assert board.status_code == 201, board.text
    return board.json()["result"]["id"]


def _publish_chart(study, chart, captured):
    board_id = _chart_board(study, chart, captured)
    published = _published(study, [_pin("chart", chart, captured)], board=board_id)
    return published.json()["result"]["id"]
