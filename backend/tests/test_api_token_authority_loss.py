"""Ending a holder's authority revokes their credentials, and admins can revoke them (#1746)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.endpoints import api_tokens
from app.db.ensure_demo_user import deactivate_demo_user
from app.db.seeds.workspaces import (
    COMPANY_HISTORY_ID,
    DEVELOPER_USER_ID,
    DEVELOPMENT_SANDBOX_ID,
    WORKSPACE_ADMIN_USER_ID,
)
from app.models.domain import DelegatedCredential
from app.services.command_receipts import advisory_lock_key
from app.services.delegated_credentials import ISSUANCE_LOCK
from tests.database_synchronization import wait_for_advisory_lock_waiter, wait_for_lock_waiters
from tests.delegated_fixtures import (
    ADMIN,
    HUMAN,
    SANDBOX,
    SCIENTIST,
    _bearer,
    _mint,
    _revocations,
    _signed_in,
    _stored,
)
from tests.delegated_fixtures import (
    delegated as delegated,
)

pytestmark = [pytest.mark.integration, pytest.mark.core]

COMPANY = str(COMPANY_HISTORY_ID)
COMPANY_SCIENTIST = "company-scientist@fermplot.local"
NOT_FOUND = {"detail": {"code": "not_found"}}


@pytest.fixture
def minted(delegated):
    """A signed-in scientist's client and engine, with one credential minted."""
    client, engine = delegated
    secret, payload = _mint(client)
    return client, engine, secret, payload["credential"]["id"]


def _assert_revoked(client, engine, secret, token_id, reason) -> None:
    refused = client.get("/api/runs", headers=_bearer(secret))
    assert refused.status_code == 401, refused.text
    assert refused.json()["detail"] == {"code": "invalid_token"}
    _assert_recorded(engine, token_id, reason)


def _assert_recorded(engine, token_id, reason) -> None:
    stored = _stored(engine, token_id)
    assert stored.revoked_at is not None
    assert stored.revoked_reason == reason
    audited = _revocations(engine, token_id)
    assert len(audited) == 1
    assert audited[0].workspace_id == stored.workspace_id
    assert audited[0].before_json["status"] == "active"
    assert audited[0].after_json["status"] == "revoked"
    assert audited[0].after_json["revoked_reason"] == reason


def test_removing_and_restoring_a_membership_leaves_the_credential_revoked(minted):
    client, engine, secret, token_id = minted
    admin = _signed_in(ADMIN)

    removed = admin.delete(f"/api/users/{DEVELOPER_USER_ID}/memberships/{SANDBOX}")
    restored = admin.post(
        f"/api/users/{DEVELOPER_USER_ID}/memberships",
        json={"workspace_id": SANDBOX, "role": "scientist"},
    )

    assert removed.status_code == 200, removed.text
    assert restored.status_code == 200, restored.text
    _assert_revoked(client, engine, secret, token_id, "membership_revoked")
    listed = client.get("/api/api-tokens", headers=HUMAN).json()["credentials"]
    assert [(row["id"], row["status"]) for row in listed] == [(token_id, "revoked")]


def test_removing_one_membership_keeps_the_holders_credentials_elsewhere(delegated):
    _, engine = delegated
    holder = _signed_in(ADMIN)
    sandbox_secret, _ = _mint(holder)
    _, company = _mint(holder, COMPANY)

    removed = holder.delete(f"/api/users/{WORKSPACE_ADMIN_USER_ID}/memberships/{COMPANY}")

    assert removed.status_code == 200, removed.text
    _assert_recorded(engine, company["credential"]["id"], "membership_revoked")
    assert holder.get("/api/runs", headers=_bearer(sandbox_secret)).status_code == 200


def test_deactivating_and_reactivating_a_user_leaves_the_credential_revoked(minted):
    client, engine, secret, token_id = minted
    admin = _signed_in(ADMIN)

    deactivated = admin.patch(f"/api/users/{DEVELOPER_USER_ID}", json={"is_active": False})
    reactivated = admin.patch(f"/api/users/{DEVELOPER_USER_ID}", json={"is_active": True})

    assert deactivated.status_code == 200, deactivated.text
    assert reactivated.status_code == 200, reactivated.text
    _assert_revoked(client, engine, secret, token_id, "user_deactivated")


@pytest.mark.parametrize("reason", ["membership_revoked", "user_deactivated"])
def test_a_credential_minted_while_its_authority_is_removed_is_revoked(delegated, reason):
    client, engine = delegated
    admin = _signed_in(ADMIN)
    user = f"/api/users/{DEVELOPER_USER_ID}"
    issuance = advisory_lock_key(DEVELOPMENT_SANDBOX_ID, DEVELOPER_USER_ID, ISSUANCE_LOCK)

    def remove():
        if reason == "membership_revoked":
            return admin.delete(f"{user}/memberships/{SANDBOX}")
        return admin.patch(user, json={"is_active": False})

    with ThreadPoolExecutor(max_workers=2) as pool, Session(engine) as blocker:
        blocker.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": issuance})
        minting = pool.submit(_mint, client)
        wait_for_advisory_lock_waiter(blocker, issuance)
        removing = pool.submit(remove)
        wait_for_lock_waiters(blocker, minimum_waiters=2)
        blocker.rollback()
        secret, payload = minting.result(timeout=10)
        removed = removing.result(timeout=10)

    assert removed.status_code == 200, removed.text
    if reason == "membership_revoked":
        restored = admin.post(
            f"{user}/memberships", json={"workspace_id": SANDBOX, "role": "scientist"}
        )
    else:
        restored = admin.patch(user, json={"is_active": True})
    assert restored.status_code == 200, restored.text
    _assert_revoked(client, engine, secret, payload["credential"]["id"], reason)


@pytest.mark.parametrize("change", ["membership_removed", "account_reactivated"])
def test_a_mint_refuses_authority_lost_after_request_admission(delegated, monkeypatch, change):
    client, engine = delegated
    admin = _signed_in(ADMIN)
    create_credential = api_tokens.create_credential
    user = f"/api/users/{DEVELOPER_USER_ID}"

    def remove_then_mint(*args, **kwargs):
        if change == "membership_removed":
            removed = admin.delete(f"{user}/memberships/{SANDBOX}")
            assert removed.status_code == 200, removed.text
        else:
            deactivated = admin.patch(user, json={"is_active": False})
            reactivated = admin.patch(user, json={"is_active": True})
            assert deactivated.status_code == reactivated.status_code == 200
        return create_credential(*args, **kwargs)

    monkeypatch.setattr(api_tokens, "create_credential", remove_then_mint)
    response = client.post(
        "/api/api-tokens",
        headers={**HUMAN, "Idempotency-Key": f"mint-{uuid4()}"},
        json={
            "name": "queued agent",
            "scopes": ["data:read"],
            "role_ceiling": "viewer",
            "resource_mode": "workspace",
        },
    )

    if change == "membership_removed":
        assert response.status_code == 404, response.text
        assert response.json() == NOT_FOUND
    else:
        assert response.status_code == 401, response.text
        assert response.json() == {"detail": {"code": "credential_revoked"}}
    with Session(engine) as db:
        assert db.query(DelegatedCredential).count() == 0


def test_closing_the_demo_account_revokes_its_credentials(delegated):
    client, engine = delegated
    secret, payload = _mint(client)

    with Session(engine) as db:
        deactivate_demo_user(db, email=SCIENTIST)

    _assert_revoked(client, engine, secret, payload["credential"]["id"], "user_deactivated")


def test_a_role_change_keeps_the_credential(delegated):
    client, _ = delegated
    secret, _ = _mint(client)
    admin = _signed_in(ADMIN)

    demoted = admin.post(
        f"/api/users/{DEVELOPER_USER_ID}/memberships",
        json={"workspace_id": SANDBOX, "role": "viewer"},
    )

    assert demoted.status_code == 200, demoted.text
    assert client.get("/api/runs", headers=_bearer(secret)).status_code == 200


def test_a_workspace_admin_revokes_a_members_credential(minted):
    client, engine, secret, token_id = minted
    admin = _signed_in(ADMIN)

    first = admin.post(f"/api/workspace-api-tokens/{token_id}/revoke", headers=HUMAN)
    second = admin.post(f"/api/workspace-api-tokens/{token_id}/revoke", headers=HUMAN)

    assert first.status_code == 200, first.text
    assert first.json()["id"] == token_id
    assert first.json()["status"] == "revoked"
    assert first.headers["Cache-Control"] == "private, no-store"
    assert second.status_code == 200, second.text
    assert second.headers["Command-Replayed"] == "true"
    assert second.json() == first.json()
    _assert_revoked(client, engine, secret, token_id, "revoked_by_workspace_admin")


def test_a_member_below_admin_may_not_revoke_anothers_credential(delegated):
    client, engine = delegated
    _, payload = _mint(client)
    token_id = payload["credential"]["id"]

    refused = client.post(f"/api/workspace-api-tokens/{token_id}/revoke", headers=HUMAN)

    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == {"code": "workspace_permission_denied"}
    assert _stored(engine, token_id).revoked_at is None


def test_a_credential_the_caller_cannot_see_is_the_generic_not_found(delegated):
    client, engine = delegated
    _, payload = _mint(client)
    token_id = payload["credential"]["id"]
    admin = _signed_in(ADMIN)
    outsider = _signed_in(COMPANY_SCIENTIST)

    other_workspace = admin.post(
        f"/api/workspace-api-tokens/{token_id}/revoke", headers={"X-Workspace-ID": COMPANY}
    )
    unknown = admin.post(f"/api/workspace-api-tokens/{uuid4()}/revoke", headers=HUMAN)
    invisible_workspace = outsider.post(
        f"/api/workspace-api-tokens/{token_id}/revoke", headers=HUMAN
    )

    assert other_workspace.status_code == unknown.status_code == 404
    assert other_workspace.json() == unknown.json() == NOT_FOUND
    assert invisible_workspace.status_code == 404, invisible_workspace.text
    assert invisible_workspace.json() == {"detail": {"code": "workspace_not_found"}}
    assert _stored(engine, token_id).revoked_at is None
    assert _revocations(engine, token_id) == []


def test_a_platform_admin_revokes_any_credential(minted):
    client, engine, secret, token_id = minted
    admin = _signed_in(ADMIN)

    misattributed = admin.post(f"/api/users/{WORKSPACE_ADMIN_USER_ID}/api-tokens/{token_id}/revoke")
    unknown = admin.post(f"/api/users/{DEVELOPER_USER_ID}/api-tokens/{uuid4()}/revoke")
    not_admin = client.post(f"/api/users/{DEVELOPER_USER_ID}/api-tokens/{token_id}/revoke")
    revoked = admin.post(f"/api/users/{DEVELOPER_USER_ID}/api-tokens/{token_id}/revoke")
    repeated = admin.post(f"/api/users/{DEVELOPER_USER_ID}/api-tokens/{token_id}/revoke")

    assert misattributed.status_code == unknown.status_code == 404
    assert misattributed.json() == unknown.json() == NOT_FOUND
    assert not_admin.status_code == 403, not_admin.text
    assert not_admin.json()["detail"] == {"code": "platform_admin_required"}
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["status"] == "revoked"
    assert revoked.headers["Cache-Control"] == "private, no-store"
    assert repeated.status_code == 200, repeated.text
    assert repeated.json() == revoked.json()
    _assert_revoked(client, engine, secret, token_id, "revoked_by_platform_admin")


def test_the_holder_still_revokes_their_own_credential(minted):
    client, engine, secret, token_id = minted

    revoked = client.post(f"/api/api-tokens/{token_id}/revoke", headers=HUMAN)

    assert revoked.status_code == 200, revoked.text
    _assert_revoked(client, engine, secret, token_id, "revoked_by_holder")
