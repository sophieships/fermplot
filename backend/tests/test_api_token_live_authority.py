"""API-token writes re-check live workspace authority before they commit (#1361)."""

from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi import Depends
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.core.authorization import require_workspace_role, require_workspace_scientist
from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID, membership_id
from app.models.domain import AuditLog, CommandReceipt, DelegatedCredential, WorkspaceMembership
from app.schemas.auth import Principal
from tests.delegated_fixtures import HUMAN, _mint, delegated as delegated

pytestmark = [pytest.mark.integration, pytest.mark.core]

_admitted = require_workspace_role("scientist")


def _removing_membership_after_admission(engine):
    def dependency(actor: Principal = Depends(_admitted)) -> Principal:
        with Session(engine) as db:
            db.execute(
                update(WorkspaceMembership)
                .where(
                    WorkspaceMembership.id
                    == membership_id(DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID)
                )
                .values(is_active=False)
            )
            db.commit()
        return actor

    return dependency


def _committed_state(engine) -> tuple:
    with Session(engine) as db:
        return (
            sorted((str(row.id), row.revoked_at) for row in db.query(DelegatedCredential)),
            db.query(AuditLog).filter(AuditLog.target_type == "delegated_credential").count(),
            db.query(CommandReceipt).count(),
        )


@pytest.mark.parametrize(
    "write",
    [
        "create",
        pytest.param(
            "revoke",
            marks=pytest.mark.xfail(
                strict=True, reason="revocation is not on run_scoped_command yet (#1361)"
            ),
        ),
    ],
)
def test_api_token_write_is_refused_when_membership_is_removed_before_commit(
    delegated, api_client, write
):
    client, engine = delegated
    _, payload = _mint(client)
    path, headers, body = {
        "create": (
            "/api/api-tokens",
            {**HUMAN, "Idempotency-Key": f"mint-{uuid4()}"},
            {
                "name": "late agent",
                "scopes": ["data:read"],
                "role_ceiling": "viewer",
                "resource_mode": "workspace",
            },
        ),
        "revoke": (f"/api/api-tokens/{payload['credential']['id']}/revoke", HUMAN, None),
    }[write]
    before = _committed_state(engine)

    api_client(
        overrides={require_workspace_scientist: _removing_membership_after_admission(engine)},
        client=client,
    )
    response = client.post(path, headers=headers, json=body)

    assert response.status_code == 404, response.text
    assert response.json() == {"detail": {"code": "not_found"}}
    after = _committed_state(engine)
    assert after == before
    assert all(revoked_at is None for _, revoked_at in after[0])
