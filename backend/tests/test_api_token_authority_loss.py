"""Ending a holder's authority revokes their credentials, and admins can revoke them (#1746)."""

from __future__ import annotations

import threading
from time import monotonic, sleep
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.db.ensure_demo_user import deactivate_demo_user
from app.db.seeds.workspaces import (
    COMPANY_HISTORY_ID,
    DEVELOPER_USER_ID,
    DEVELOPMENT_SANDBOX_ID,
    WORKSPACE_ADMIN_USER_ID,
)
from app.main import app
from app.models.domain import AuditLog, DelegatedCredential
from app.services.command_receipts import advisory_lock_key
from app.services.delegated_credentials import ISSUANCE_LOCK
from tests.database_synchronization import wait_for_advisory_lock_waiter
from tests.delegated_fixtures import (
    ADMIN,
    HUMAN,
    SANDBOX,
    SCIENTIST,
    _bearer,
    _mint,
    _sign_in,
    delegated as delegated,
)

pytestmark = [pytest.mark.integration, pytest.mark.core]

COMPANY = str(COMPANY_HISTORY_ID)
COMPANY_SCIENTIST = "company-scientist@fermplot.local"
NOT_FOUND = {"detail": {"code": "not_found"}}


def _stored(engine, token_id) -> DelegatedCredential:
    with Session(engine) as db:
        return db.get(DelegatedCredential, UUID(str(token_id)))


def _revocation_audit(engine, token_id) -> list[AuditLog]:
    with Session(engine) as db:
        return list(
            db.scalars(
                select(AuditLog).where(
                    AuditLog.target_type == "delegated_credential",
                    AuditLog.action == "update",
                    AuditLog.target_id == str(token_id),
                )
            )
        )


def _assert_revoked(client, engine, secret, token_id, reason) -> None:
    refused = client.get("/api/runs", headers=_bearer(secret))
    assert refused.status_code == 401, refused.text
    assert refused.json()["detail"] == {"code": "invalid_token"}
    _assert_recorded(engine, token_id, reason)


def _assert_recorded(engine, token_id, reason) -> None:
    stored = _stored(engine, token_id)
    assert stored.revoked_at is not None
    assert stored.revoked_reason == reason
    audited = _revocation_audit(engine, token_id)
    assert len(audited) == 1
    assert audited[0].workspace_id == stored.workspace_id
    assert audited[0].before_json["status"] == "active"
    assert audited[0].after_json["status"] == "revoked"
    assert audited[0].after_json["revoked_reason"] == reason


def _signed_in(email: str) -> TestClient:
    client = TestClient(app)
    _sign_in(client, email)
    return client


def test_removing_and_restoring_a_membership_leaves_the_credential_revoked(delegated):
    client, engine = delegated
    secret, payload = _mint(client)
    token_id = payload["credential"]["id"]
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
    company = holder.post(
        "/api/api-tokens",
        headers={"X-Workspace-ID": COMPANY, "Idempotency-Key": f"mint-{uuid4()}"},
        json={
            "name": "company agent",
            "scopes": ["data:read"],
            "role_ceiling": "viewer",
            "resource_mode": "workspace",
        },
    )
    assert company.status_code == 201, company.text

    removed = holder.delete(f"/api/users/{WORKSPACE_ADMIN_USER_ID}/memberships/{COMPANY}")

    assert removed.status_code == 200, removed.text
    _assert_recorded(engine, company.json()["credential"]["id"], "membership_revoked")
    assert holder.get("/api/runs", headers=_bearer(sandbox_secret)).status_code == 200


def test_deactivating_and_reactivating_a_user_leaves_the_credential_revoked(delegated):
    client, engine = delegated
    secret, payload = _mint(client)
    token_id = payload["credential"]["id"]
    admin = _signed_in(ADMIN)

    deactivated = admin.patch(f"/api/users/{DEVELOPER_USER_ID}", json={"is_active": False})
    reactivated = admin.patch(f"/api/users/{DEVELOPER_USER_ID}", json={"is_active": True})

    assert deactivated.status_code == 200, deactivated.text
    assert reactivated.status_code == 200, reactivated.text
    _assert_revoked(client, engine, secret, token_id, "user_deactivated")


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


def test_a_workspace_admin_revokes_a_members_credential(delegated):
    client, engine = delegated
    secret, payload = _mint(client)
    token_id = payload["credential"]["id"]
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
    assert _revocation_audit(engine, token_id) == []


def test_a_platform_admin_revokes_any_credential(delegated):
    client, engine = delegated
    secret, payload = _mint(client)
    token_id = payload["credential"]["id"]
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


def test_the_holder_still_revokes_their_own_credential(delegated):
    client, engine = delegated
    secret, payload = _mint(client)
    token_id = payload["credential"]["id"]

    revoked = client.post(f"/api/api-tokens/{token_id}/revoke", headers=HUMAN)

    assert revoked.status_code == 200, revoked.text
    _assert_revoked(client, engine, secret, token_id, "revoked_by_holder")



def _wait_for_waiters(observer: Session, count: int) -> None:
    deadline = monotonic() + 10
    waiting = text("SELECT count(DISTINCT pid) FROM pg_locks WHERE NOT granted")
    while observer.scalar(waiting) < count:
        assert monotonic() < deadline, f"fewer than {count} sessions waited"
        sleep(0.01)


def test_a_credential_minted_while_the_membership_is_removed_is_revoked(delegated):
    client, engine = delegated
    admin = _signed_in(ADMIN)
    issuance = advisory_lock_key(DEVELOPMENT_SANDBOX_ID, DEVELOPER_USER_ID, ISSUANCE_LOCK)
    answers: dict[str, object] = {}

    def mint() -> None:
        answers["mint"] = client.post(
            "/api/api-tokens",
            headers={**HUMAN, "Idempotency-Key": f"mint-{uuid4()}"},
            json={
                "name": "racing agent",
                "scopes": ["data:read"],
                "role_ceiling": "viewer",
                "resource_mode": "workspace",
            },
        )

    def remove() -> None:
        answers["remove"] = admin.delete(f"/api/users/{DEVELOPER_USER_ID}/memberships/{SANDBOX}")

    with Session(engine) as blocker:
        blocker.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": issuance})
        minting = threading.Thread(target=mint)
        minting.start()
        wait_for_advisory_lock_waiter(blocker, issuance)
        removing = threading.Thread(target=remove)
        removing.start()
        _wait_for_waiters(blocker, 2)
        blocker.rollback()
    minting.join(timeout=10)
    removing.join(timeout=10)

    assert answers["mint"].status_code == 201, answers["mint"].text
    assert answers["remove"].status_code == 200, answers["remove"].text
    with Session(engine) as db:
        held = db.scalars(
            select(DelegatedCredential.id).where(
                DelegatedCredential.user_id == DEVELOPER_USER_ID,
                DelegatedCredential.workspace_id == DEVELOPMENT_SANDBOX_ID,
            )
        ).all()
    assert [str(token_id) for token_id in held] == [answers["mint"].json()["credential"]["id"]]
    _assert_recorded(engine, held[0], "membership_revoked")
