"""The sandbox, personas and signed-in client the delegated-credential suites share."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.main import app
from app.models.domain import (
    AuditLog,
    DelegatedCredential,
    Experiment,
    MeasurementType,
    Role,
    Run,
    Unit,
    User,
    WorkspaceMembership,
)
from tests.password_fixtures import suite_password_hash

SANDBOX = str(DEVELOPMENT_SANDBOX_ID)
HUMAN = {"X-Workspace-ID": SANDBOX}
SUITE_PASSWORD = "delegated-suite-password"
SCIENTIST = "developer@fermplot.local"
ADMIN = "workspace-administrator@fermplot.local"
VIEWER = "sandbox-viewer@fermplot.local"
TECHNICIAN = "sandbox-technician@fermplot.local"
VIEWER_USER_ID = UUID("00000000-0000-0000-0000-0000000005f1")
TECHNICIAN_USER_ID = UUID("00000000-0000-0000-0000-0000000005f2")
FIRST_RUN = UUID("00000000-0000-0000-0000-0000000005a1")
SECOND_RUN = UUID("00000000-0000-0000-0000-0000000005a2")
STUDY = UUID("00000000-0000-0000-0000-0000000005e1")
METRIC = UUID("00000000-0000-0000-0000-0000000005c1")
METRIC_CODE = "delegated_probe_metric"


def _sign_in(client, email: str) -> None:
    answered = client.post("/api/auth/login", json={"email": email, "password": SUITE_PASSWORD})
    assert answered.status_code == 200, answered.text


def _seed_member(db, *, user_id: UUID, email: str, name: str, role: str, password: str) -> None:
    role_id = db.query(Role.id).filter(Role.name == role).scalar()
    db.add(User(id=user_id, email=email, display_name=name, password_hash=password, is_active=True))
    db.flush()
    db.add(
        WorkspaceMembership(
            id=uuid4(),
            workspace_id=DEVELOPMENT_SANDBOX_ID,
            user_id=user_id,
            role_id=role_id,
            is_active=True,
        )
    )


@pytest.fixture
def delegated(guarded_database, monkeypatch):
    """Seed one sandbox workspace with two runs and yield a signed-in dispatch client."""
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "jwt")
    monkeypatch.setenv("JWT_SECRET", "delegated-suite-secret-of-sufficient-length")
    monkeypatch.setenv("FEATURE_AGENT_ACCESS_ENABLED", "true")
    monkeypatch.setenv("FEATURE_ARTIFACTS_ENABLED", "false")
    engine = create_engine(guarded_database.database_url)
    with Session(engine) as db:
        seed_development(db)
        db.add_all(
            Run(id=run_id, workspace_id=DEVELOPMENT_SANDBOX_ID, name=name, status="completed")
            for run_id, name in ((FIRST_RUN, "granted run"), (SECOND_RUN, "withheld run"))
        )
        db.add(Experiment(id=STUDY, workspace_id=DEVELOPMENT_SANDBOX_ID, name="Probe study"))
        unit = Unit(
            id=uuid4(), symbol="dpm", name="Delegated probe unit", unit_type="concentration"
        )
        db.add(unit)
        db.flush()
        db.add(
            MeasurementType(
                id=METRIC,
                code=METRIC_CODE,
                name="Delegated probe metric",
                data_type="numeric",
                default_unit_id=unit.id,
                is_active=True,
                is_reviewed=True,
                current_version=1,
            )
        )
        password = suite_password_hash(SUITE_PASSWORD)
        db.execute(text("UPDATE users SET password_hash = :hash"), {"hash": password})
        _seed_member(
            db,
            user_id=VIEWER_USER_ID,
            email=VIEWER,
            name="Sandbox Viewer",
            role="viewer",
            password=password,
        )
        _seed_member(
            db,
            user_id=TECHNICIAN_USER_ID,
            email=TECHNICIAN,
            name="Sandbox Technician",
            role="technician",
            password=password,
        )
        db.commit()
    with TestClient(app) as client:
        _sign_in(client, SCIENTIST)
        yield client, engine
    engine.dispose()


def _mint(client, workspace: str = SANDBOX, **overrides) -> tuple[str, dict]:
    body = {
        "name": "local agent",
        "scopes": ["data:read"],
        "role_ceiling": "viewer",
        "resource_mode": "workspace",
        **overrides,
    }
    response = client.post(
        "/api/api-tokens",
        headers={
            "X-Workspace-ID": workspace,
            "Idempotency-Key": overrides.pop("key", f"mint-{uuid4()}"),
        },
        json=body,
    )
    assert response.status_code == 201, response.text
    payload = response.json()
    return payload["secret"], payload


def _bearer(secret: str, workspace: str = SANDBOX) -> dict:
    return {"Authorization": f"Bearer {secret}", "X-Workspace-ID": workspace}


def _signed_in(email: str) -> TestClient:
    client = TestClient(app)
    _sign_in(client, email)
    return client


def _stored(engine, token_id) -> DelegatedCredential:
    with Session(engine) as db:
        return db.get(DelegatedCredential, UUID(str(token_id)))


def _revocations(engine, token_id) -> list[AuditLog]:
    with Session(engine) as db:
        return (
            db.query(AuditLog)
            .filter_by(target_type="delegated_credential", action="update", target_id=str(token_id))
            .all()
        )
