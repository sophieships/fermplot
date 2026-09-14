"""Shared planning command setup and authored request helpers."""

from datetime import datetime, timezone
from uuid import uuid4
import json

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
import pytest

from app.api.endpoints import upload
from app.core.auth import require_auth
from app.core.rate_limit import limiter
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID, membership_id
from app.main import app
from app.models.domain import (
    AuditLog,
    CommandReceipt,
    Experiment,
    ExperimentChange,
    Role,
    WorkspaceMembership,
    Run,
    RunEvent,
)
from app.schemas.auth import Principal, WorkspaceAccess


@pytest.fixture
def planning(guarded_database, monkeypatch):
    limiter.reset()
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    monkeypatch.setenv("FEATURE_PLANNING_ENABLED", "true")
    monkeypatch.delenv("COMMAND_LOCK_TIMEOUT_MS", raising=False)
    monkeypatch.delenv("COMMAND_STATEMENT_TIMEOUT_MS", raising=False)
    engine = create_engine(guarded_database.database_url)
    with Session(engine) as db:
        seed_development(db)
        db.commit()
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
            yield client, engine, actor
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
        limiter.reset()


def _create(client, *, key="planning-create-01", **fields):
    return client.post(
        "/api/experiments",
        headers={"Idempotency-Key": key},
        json={
            "name": "pH screen",
            "experiment_type": "optimization",
            **fields,
        },
    )


def _counts(engine):
    with Session(engine) as db:
        return tuple(
            db.query(model).count()
            for model in (Experiment, ExperimentChange, CommandReceipt, AuditLog)
        )


def _design_edit(client, experiment_id, path, body, *, key=None, etag=None):
    if etag is None:
        etag = client.get(f"/api/experiments/{experiment_id}").headers["ETag"]
    return client.put(
        f"/api/experiments/{experiment_id}/{path}",
        headers={"Idempotency-Key": key or str(uuid4()), "If-Match": etag},
        json=body,
    )


def _design_seed(client):
    experiment_id = _create(client).json()["result"]["id"]
    factor = _design_edit(
        client,
        experiment_id,
        "factors",
        {
            "factors": [
                {"name": "pH", "kind": "numeric", "dimensionless": True, "position": 1},
                {"name": "Feed", "kind": "categorical", "levels": ["A", "B"], "position": 2},
            ]
        },
    )
    assert factor.status_code == 200, factor.text
    units = _design_edit(
        client,
        experiment_id,
        "design-units",
        {
            "units": [
                {"label": "Control", "sample_role": "control", "position": 1, "placement": "A1"},
                {
                    "label": "Treatment",
                    "sample_role": "treatment",
                    "position": 2,
                    "placement": "A2",
                },
            ]
        },
    )
    assert units.status_code == 200, units.text
    factor_read = client.get(f"/api/experiments/{experiment_id}/factors")
    unit_read = client.get(f"/api/experiments/{experiment_id}/design-units")
    assert factor_read.status_code == unit_read.status_code == 200
    return experiment_id, factor_read.json()["factors"], unit_read.json()["units"]


def _execution_rows(engine, *, statuses=("completed",), experiment_id=None):

    identifiers = [uuid4() for _ in statuses]
    with Session(engine) as db:
        db.add_all(
            [
                Run(
                    id=identifier,
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    experiment_id=experiment_id,
                    name=f"Execution {index}",
                    status=status,
                    data_revision=7,
                )
                for index, (identifier, status) in enumerate(
                    zip(identifiers, statuses, strict=True)
                )
            ]
        )
        db.flush()
        db.add(
            RunEvent(
                run_id=identifiers[0],
                event_type="harvest",
                event_ts_utc=datetime(2026, 9, 1, tzinfo=timezone.utc),
            )
        )
        db.commit()
    return [str(identifier) for identifier in identifiers]


def _binding_command(client, experiment_id, body, *, key=None, etag=None):
    if etag is None:
        etag = client.get(f"/api/experiments/{experiment_id}").headers["ETag"]
    return client.post(
        f"/api/experiments/{experiment_id}/runs",
        json=body,
        headers={"Idempotency-Key": key or str(uuid4()), "If-Match": etag},
    )


def _unassign_command(client, experiment_id, run_id, *, reason="Wrong execution"):
    etag = client.get(f"/api/experiments/{experiment_id}").headers["ETag"]
    return client.post(
        f"/api/experiments/{experiment_id}/runs/{run_id}/unassign",
        json={"reason": reason},
        headers={"Idempotency-Key": str(uuid4()), "If-Match": etag},
    )


def _transition(client, experiment_id, body, *, key=None, etag=None):
    if etag is None:
        etag = client.get(f"/api/experiments/{experiment_id}").headers["ETag"]
    return client.post(
        f"/api/experiments/{experiment_id}/transitions", json=body,
        headers={"Idempotency-Key": key or str(uuid4()), "If-Match": etag},
    )


def _planning_role(engine, actor, role):
    actor.active_workspace.role = role
    with Session(engine) as db:
        db.query(WorkspaceMembership).filter(
            WorkspaceMembership.id == membership_id(DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID)
        ).update({"role_id": db.query(Role.id).filter(Role.name == role).scalar()})
        db.commit()


def _move_request(client, moves, *, revisions=None, key=None):
    if revisions is None:
        parents = {
            value for item in moves
            for value in (item["experiment_id"], item["expected_home_experiment_id"])
            if value is not None
        }
        revisions = {
            value: client.get(f"/api/experiments/{value}").json()["record_revision"]
            for value in parents
        }
    body = {"reason": "Correct study membership", "moves": moves, "expected_revisions": revisions}
    response = client.post(
        "/api/experiments/move-runs", json=body,
        headers={"Idempotency-Key": key or str(uuid4())},
    )
    return response, body


def _duplicate_command(client, source, body, *, key=None, etag=None):
    if etag is None:
        etag = client.get(f"/api/experiments/{source}").headers["ETag"]
    return client.post(f"/api/experiments/{source}/duplicate", json=body,
                       headers={"Idempotency-Key": key or str(uuid4()), "If-Match": etag})


def _destination_upload(client, experiment_id, unit_id, *, key=None, etag=None, content=None, **data):

    if etag is None:
        etag = client.get(f"/api/experiments/{experiment_id}").headers["ETag"]
    return client.post(
        "/api/upload",
        headers={"Idempotency-Key": key or str(uuid4()), "If-Match": etag},
        data={"destination": json.dumps({"experiment_id": experiment_id, "unit_id": unit_id}),
              "timezone": "UTC", **data},
        files={"file": ("planned.csv", content or b"Time (h),OD 600\n0,0.1\n1,0.2\n", "text/csv")},
    )


def _destination_fixture(planning, monkeypatch, tmp_path):

    client, engine, actor = planning
    monkeypatch.setattr(upload, "UPLOAD_STORAGE_DIR", tmp_path)
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    experiment_id, _, units = _design_seed(client)
    return client, engine, actor, experiment_id, units[0]["id"]
