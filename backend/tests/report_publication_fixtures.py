"""Shared report publication fixtures for integration suites."""

from copy import deepcopy
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import (
    DEVELOPER_USER_ID,
    DEVELOPMENT_SANDBOX_ID,
)
from app.models.domain import Board
from tests import database_snapshots
from tests.artifact_fixtures import (
    PREPARED_STUDY,
    _created_artifact,
    _detail,
    _kpi_spec,
    _markdown_spec,
    _table_spec,
    _timeseries_spec,
    artifact_study,
    build_study,
    prepare_artifact_study,
    restored_study,
    seed_series_catalogue,
    series_actor,
    series_environment,
)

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


def _publication_source(request):
    """Start a test that uses this module's ``study`` from a snapshot of it."""
    module = request.module
    if (
        "study" not in request.fixturenames
        or getattr(module, "study", None) is not study
        or getattr(module, "artifact_study", None) is not artifact_study
    ):
        return None
    snapshot = _prepared_publication(request, with_items="items" in request.fixturenames)
    request.node.stash[PREPARED_STUDY] = snapshot
    return snapshot.database


database_snapshots.DATABASE_SOURCES.append(_publication_source)


def _prepared_publication(request, *, with_items):
    """Return the snapshot of a study and its empty board, or of one that also has ``items``."""
    key = ("publication", with_items)
    if (snapshot := database_snapshots.find(key)) is not None:
        return snapshot
    parent = _prepared_publication(request, with_items=False) if with_items else None

    database = request.getfixturevalue("guarded_database")
    request.getfixturevalue("reset_guarded_database")(parent.database if parent else None)
    root = request.getfixturevalue("tmp_path_factory").mktemp("publication")
    engine = create_engine(database.database_url)
    actor = series_actor(request.getfixturevalue("principal_factory"))
    client = request.getfixturevalue("api_client")(principal=actor, lifespan=False)
    with pytest.MonkeyPatch.context() as patch:
        series_environment(patch)
        if parent:
            built = restored_study(parent, client, engine, actor, root)
            items = _document(built)
        else:
            built = build_study(client, engine, actor, seed_series_catalogue(engine), root)
            prepare_artifact_study(built, root)
            _add_board(engine)
            items = None
    engine.dispose()
    return database_snapshots.take(
        key, working=database, files=root, state=SimpleNamespace(study=built, items=items)
    )


@pytest.fixture
def study(artifact_study, monkeypatch, request):
    monkeypatch.setenv("FEATURE_REPORTS_ENABLED", "true")
    if PREPARED_STUDY not in request.node.stash:
        _add_board(artifact_study.engine)
    return artifact_study


@pytest.fixture
def items(study, request):
    """Return pins of a current chart, table, KPI and cited narrative, not yet on the board."""
    return deepcopy(request.node.stash[PREPARED_STUDY].state.items)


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


def _publish_chart(study, chart, captured):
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
    published = _published(
        study, [_pin("chart", chart, captured)], board=board.json()["result"]["id"]
    )
    return published.json()["result"]["id"]
