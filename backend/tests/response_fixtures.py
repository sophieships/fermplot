"""Shared response authoring, catalogue and worker claim fixtures."""

from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.core import capabilities
from app.core.auth import require_auth
from app.core.rate_limit import limiter
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID
from app.main import app
from app.models.domain import MeasurementType, Run, Unit, UnitAlias
from app.schemas.auth import Principal, WorkspaceAccess
from app.schemas.catalogue_readiness import PilotCataloguePlan
from app.services.catalogue_readiness import catalogue_snapshot
from app.services.pilot_catalogue_plans import register_pilot_plan
from app.workers.process_identity import HostIdentity
from app.workers.response_control import claim_next_attempt


HOST = HostIdentity(boot_id=uuid4(), pid_namespace_inode=4026531836, service_instance_id=uuid4())


@pytest.fixture
def responses(guarded_database, monkeypatch):
    limiter.reset()
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    monkeypatch.setenv("FEATURE_PLANNING_ENABLED", "true")
    monkeypatch.setenv("FEATURE_RESPONSES_ENABLED", "true")
    monkeypatch.setattr(capabilities, "IMPLEMENTED_CAPABILITIES", frozenset({"planning", "responses"}))
    monkeypatch.setenv("COMMAND_LOCK_TIMEOUT_MS", "500")
    monkeypatch.setenv("COMMAND_STATEMENT_TIMEOUT_MS", "5000")
    engine = create_engine(guarded_database.database_url)
    with Session(engine) as db:
        seed_development(db)
        unit = Unit(id=uuid4(), symbol="g/L-synthetic", name="synthetic grams per litre", unit_type="test")
        db.add(unit)
        db.flush()
        metric = MeasurementType(
            id=uuid4(), code="synthetic_titer", name="Synthetic titer", data_type="numeric",
            default_unit_id=unit.id, is_active=True, is_reviewed=True, current_version=1,
        )
        db.add(metric)
        db.commit()
        catalogue = dict(unit_id=unit.id, metric_id=metric.id)
    actor = Principal(
        id=DEVELOPER_USER_ID, display_name="Developer", principal_type="user", roles=["scientist"],
        active_workspace=WorkspaceAccess(
            id=DEVELOPMENT_SANDBOX_ID, slug="development-sandbox", name="Sandbox", role="scientist"
        ),
    )
    app.dependency_overrides[require_auth] = lambda: actor
    try:
        with TestClient(app) as client:
            yield client, engine, actor, catalogue
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
        limiter.reset()


def _plan(db, catalogue, **overrides) -> PilotCataloguePlan:
    metrics = db.scalars(select(MeasurementType).order_by(MeasurementType.id)).all()
    units = db.scalars(select(Unit).order_by(Unit.id)).all()
    aliases = db.scalars(select(UnitAlias).order_by(UnitAlias.id)).all()
    approval = {
        "metric_id": catalogue["metric_id"], "canonical_unit_id": catalogue["unit_id"],
        "dimensionless": False, "source_unit_ids": [], "rationale": "Explicit synthetic fixture",
        **overrides,
    }
    return PilotCataloguePlan(
        schema_version=1,
        expected_catalogue_digest=catalogue_snapshot(metrics, units, aliases)["catalogue_digest"],
        reviewer="Synthetic fixture reviewer (not a pilot approval)",
        reviewed_at=datetime(2026, 9, 5, tzinfo=timezone.utc),
        metrics=[approval],
    )


def _activate_plan(engine, catalogue) -> UUID:
    with Session(engine) as db:
        registration, report = register_pilot_plan(
            db, plan=_plan(db, catalogue), operator="test-operator", activate=True
        )
        assert report["ready"], report["issues"]
        db.commit()
        return registration.id


def _spec(catalogue, method="max:v1"):
    return {
        "input": {"metric_id": str(catalogue["metric_id"]), "source_kind": "measurements"},
        "calculation": {"method": method},
        "output": {"unit_id": str(catalogue["unit_id"])},
    }


def _experiment_with_runs(client, engine, *, runs=2):
    created = client.post(
        "/api/experiments", headers={"Idempotency-Key": str(uuid4())},
        json={"name": "Titer study", "experiment_type": "optimization"},
    )
    assert created.status_code == 201, created.text
    experiment_id = UUID(created.json()["result"]["id"])
    with Session(engine) as db:
        rows = [
            Run(id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, experiment_id=experiment_id,
                name=f"Home {index}", status="completed")
            for index in range(runs)
        ]
        foreign = Run(id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, name="Unhomed", status="completed")
        db.add_all([*rows, foreign])
        db.commit()
        return experiment_id, [row.id for row in rows], foreign.id


def _etag(client, experiment_id):
    return client.get(f"/api/experiments/{experiment_id}").headers["ETag"]


def _put_responses(client, experiment_id, body, *, key=None, etag=None):
    return client.put(
        f"/api/experiments/{experiment_id}/responses", json=body,
        headers={"Idempotency-Key": key or str(uuid4()), "If-Match": etag or _etag(client, experiment_id)},
    )


def _recompute(client, experiment_id, body, *, key=None, etag=None, headers=None):
    request_headers = {"Idempotency-Key": key or str(uuid4())}
    if etag is not False:
        request_headers["If-Match"] = etag or _etag(client, experiment_id)
    return client.post(
        f"/api/experiments/{experiment_id}/responses/recompute", json=body,
        headers={**request_headers, **(headers or {})},
    )


def _versions(client, experiment_id):
    listed = client.get(f"/api/experiments/{experiment_id}/responses")
    assert listed.status_code == 200, listed.text
    return {row["label"]: row for row in listed.json()["responses"]}


def _queued_jobs(client, engine, catalogue, *, runs):
    experiment_id, run_ids, _ = _experiment_with_runs(client, engine, runs=runs)
    _activate_plan(engine, catalogue)
    _put_responses(client, experiment_id, {"responses": [{"label": "Titer", "position": 1, "is_primary": True, "spec": _spec(catalogue)}]})
    version_id = _versions(client, experiment_id)["Titer"]["active_spec"]["id"]
    admitted = _recompute(client, experiment_id, {"run_ids": [str(run) for run in run_ids], "spec_version_ids": [version_id]})
    assert admitted.status_code == 202, admitted.text
    return experiment_id


def _claim(db, **overrides):
    return claim_next_attempt(db, host=HOST, supervisor_pid=4242, supervisor_start_ticks=1, **overrides)
