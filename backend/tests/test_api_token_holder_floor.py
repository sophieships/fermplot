"""A holder below scientist may list and revoke their own credentials but not mint (#1489)."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID, membership_id
from app.models.domain import AuditLog, Role, WorkspaceMembership
from tests.delegated_fixtures import (
    HUMAN,
    TECHNICIAN,
    VIEWER,
    _bearer,
    _mint,
    _sign_in,
)
from tests.delegated_fixtures import (
    delegated as delegated,
)

pytestmark = pytest.mark.integration

MINT_BODY = {
    "name": "under-authorized agent",
    "scopes": ["data:read"],
    "role_ceiling": "viewer",
    "resource_mode": "workspace",
}


def _mint_as(client):
    return client.post(
        "/api/api-tokens", headers={**HUMAN, "Idempotency-Key": f"mint-{uuid4()}"}, json=MINT_BODY
    )


@pytest.mark.parametrize("email", [VIEWER, TECHNICIAN])
def test_below_scientist_a_session_may_not_mint_or_reach_another_holders_credential(
    delegated, email
):
    client, _ = delegated
    _, payload = _mint(client)
    _sign_in(client, email)

    listed = client.get("/api/api-tokens", headers=HUMAN)
    minted = _mint_as(client)
    revoked = client.post(f"/api/api-tokens/{payload['credential']['id']}/revoke", headers=HUMAN)

    assert listed.status_code == 200, listed.text
    assert listed.json() == {"credentials": []}
    assert minted.status_code == 403, minted.text
    assert minted.json()["detail"] == {"code": "workspace_permission_denied"}
    assert revoked.status_code == 404, revoked.text
    assert revoked.json()["detail"] == {"code": "not_found"}
    for answered in (listed, minted, revoked):
        assert answered.headers["Cache-Control"] == "private, no-store"


def test_a_holder_demoted_to_viewer_lists_and_revokes_their_own_credential(delegated):
    client, engine = delegated
    secret, payload = _mint(client)
    token_id = payload["credential"]["id"]
    with Session(engine) as db:
        db.execute(
            update(WorkspaceMembership)
            .where(
                WorkspaceMembership.id == membership_id(DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID)
            )
            .values(role_id=select(Role.id).where(Role.name == "viewer").scalar_subquery())
        )
        db.commit()
    assert client.get("/api/runs", headers=_bearer(secret)).status_code == 200

    listed = client.get("/api/api-tokens", headers=HUMAN)
    minted = _mint_as(client)
    revoked = client.post(f"/api/api-tokens/{token_id}/revoke", headers=HUMAN)
    after = client.get("/api/runs", headers=_bearer(secret))

    assert listed.status_code == 200, listed.text
    assert [row["id"] for row in listed.json()["credentials"]] == [token_id]
    assert minted.status_code == 403, minted.text
    assert minted.json()["detail"] == {"code": "workspace_permission_denied"}
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["status"] == "revoked"
    assert after.status_code == 401
    assert after.json()["detail"] == {"code": "invalid_token"}
    with Session(engine) as db:
        audited = db.scalars(
            select(AuditLog.id).where(
                AuditLog.target_type == "delegated_credential",
                AuditLog.action == "update",
                AuditLog.target_id == token_id,
            )
        ).all()
    assert len(audited) == 1
