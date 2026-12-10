"""The sandbox, personas and signed-in client the delegated-credential suites share."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.core.delegated_credentials import issue_secret
from app.core.digests import sha256_hex, short_fingerprint
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID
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
from app.schemas.auth import DelegatedGrant, Principal, WorkspaceAccess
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
METRIC_UNIT = UUID("00000000-0000-0000-0000-0000000005c2")
DRAFT_SCOPES = [
    "data:read",
    "experiments:read",
    "artifacts:read",
    "artifacts:draft",
    "templates:read",
]


def _series_query() -> dict:
    return {
        "kind": "series",
        "series_representation": "acquisition-v1",
        "run_ids": [str(FIRST_RUN)],
        "metric_ids": [str(METRIC)],
    }


def _markdown_spec() -> dict:
    return {
        "kind": "markdown:v1",
        "title": "Interpretation",
        "blocks": [{"type": "paragraph", "content": [{"type": "text", "value": "Higher titre."}]}],
    }


def _timeseries_spec() -> dict:
    return {"kind": "timeseries:v1", "title": "Titre over time", "query": _series_query()}


def _artifact_body() -> dict:
    return {"spec": _markdown_spec()}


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
            id=METRIC_UNIT, symbol="dpm", name="Delegated probe unit", unit_type="concentration"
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


def seed_credential(engine, expires: str) -> tuple[str, dict]:
    """Insert a viewer ``data:read`` credential expiring at the SQL expression ``expires``."""
    secret = issue_secret()
    digest = sha256_hex(secret.encode())
    credential = {
        "id": str(uuid4()),
        "fingerprint": short_fingerprint(digest.encode()),
        "role_ceiling": "viewer",
    }
    with Session(engine) as db:
        credential["expires_at"] = (
            db.execute(
                text(
                    "INSERT INTO delegated_credentials ("
                    " id, workspace_id, user_id, name, secret_hash, fingerprint,"
                    " role_ceiling, resource_mode, issued_at, expires_at)"
                    " VALUES (:id, :workspace, :user, 'clock probe', :digest, :fingerprint,"
                    f" 'viewer', 'workspace', now(), {expires}) RETURNING expires_at"
                ),
                {
                    "id": credential["id"],
                    "workspace": DEVELOPMENT_SANDBOX_ID,
                    "user": DEVELOPER_USER_ID,
                    "digest": digest,
                    "fingerprint": credential["fingerprint"],
                },
            )
            .scalar_one()
            .isoformat()
        )
        db.execute(
            text(
                "INSERT INTO delegated_credential_scopes (credential_id, scope)"
                " VALUES (:id, 'data:read')"
            ),
            {"id": credential["id"]},
        )
        db.commit()
    return secret, credential


def borrowed_principal(credential: dict, scopes: list[str]) -> Principal:
    """Return the developer as the edge resolves them under the minted ``credential``."""
    grant = DelegatedGrant(
        credential_id=UUID(credential["id"]),
        fingerprint=credential["fingerprint"],
        workspace_id=DEVELOPMENT_SANDBOX_ID,
        role_ceiling=credential["role_ceiling"],
        resource_mode="workspace",
        scopes=frozenset(scopes),
        run_ids=frozenset(),
        expires_at=datetime.fromisoformat(credential["expires_at"]),
    )
    return Principal(
        id=DEVELOPER_USER_ID,
        display_name="Developer via agent",
        principal_type="user",
        roles=[],
        credential_type="delegated",
        credential_expires_at=grant.expires_at,
        delegated=grant,
        active_workspace=WorkspaceAccess(
            id=DEVELOPMENT_SANDBOX_ID,
            slug="development-sandbox",
            name="Development Sandbox",
            role="scientist",
        ),
    )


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
