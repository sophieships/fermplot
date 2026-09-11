"""Shared report publication fixtures for integration suites."""

from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core import capabilities
from app.core.auth import require_auth
from app.core.rate_limit import limiter
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import (
    DEVELOPER_USER_ID,
    DEVELOPMENT_SANDBOX_ID,
)
from app.main import app
from app.models.domain import (
    Board,
    MeasurementType,
    Unit,
)
from app.schemas.auth import Principal, WorkspaceAccess
from tests.artifact_fixtures import (
    _kpi_spec,
    _markdown_spec,
    _table_spec,
    _timeseries_spec,
    build_study,
)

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
