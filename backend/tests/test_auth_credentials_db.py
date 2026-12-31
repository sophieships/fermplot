"""Sign-in, sign-out and refresh on PostgreSQL: answers, cookies and the rows they leave."""

from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select, update

from app.auth import ROTATION_GRACE
from app.core.digests import short_fingerprint
from app.core.passwords import verify_password
from app.core.tokens import (
    issue_invite_token,
    issue_password_reset_token,
    issue_refresh_token,
)
from app.db.database import SessionLocal
from app.models.domain import AccessRequest, AuditLog, User, UserSession
from app.workers.session_purge import purge_once
from tests.factories.access_requests import commit_access_request, commit_workspace
from tests.factories.access_requests import mail as mail
from tests.factories.credentials import (
    EACH_RECOVERY,
    INVALID_CREDENTIALS,
    INVALID_REFRESH,
    LOGOUT,
    PASSWORD,
    RECOVERY,
    REPLACEMENT,
    REQUEST_ACCESS,
    account,
    assert_session_cookies,
    audit_events,
    coded,
    cookie_headers,
    credential_state,
    families,
    recovery_token,
    redeem,
    refresh_with,
    sign_in,
    store_hash,
    stored_hash,
    superseded_hash,
)
from tests.factories.credentials import (
    credential_client as credential_client,
)
from tests.factories.credentials import (
    demo_account as demo_account,
)
from tests.factories.users import commit_membership, commit_session
from tests.factories.users import login_mode as login_mode

pytestmark = pytest.mark.integration


def _signed_in(client) -> str:
    response = sign_in(client)
    assert response.status_code == 200, response.text
    return assert_session_cookies(response)


def _age_family(family_id, *, rotated: timedelta | None = None, created: timedelta | None = None):
    values = {}
    if rotated is not None:
        values["last_rotated_at"] = func.now() - rotated
    if created is not None:
        values["created_at"] = func.now() - created
    with SessionLocal() as db:
        db.execute(update(UserSession).where(UserSession.id == family_id).values(**values))
        db.commit()


def test_login_refusals_write_nothing(credential_client):
    user_id = account()
    refresh = issue_refresh_token(user_id, session_id=uuid4())
    account("inactive@example.com", is_active=False)
    store_hash(account("passwordless@example.com"), None)
    before = credential_state()

    for email, password in (
        ("ada@example.com", "not-the-suite-password"),
        ("ada@example.com", refresh),
        ("nobody@example.com", PASSWORD),
        ("inactive@example.com", PASSWORD),
        ("passwordless@example.com", PASSWORD),
    ):
        response = sign_in(credential_client, email, password)

        assert coded(response) == INVALID_CREDENTIALS, email
        assert cookie_headers(response) == {}, email
        assert credential_state() == before, email


def test_login_rehash_replaces_a_superseded_hash(credential_client):
    user_id = account()
    old = superseded_hash(PASSWORD)
    store_hash(user_id, old)

    assert sign_in(credential_client).status_code == 200

    assert stored_hash(user_id) != old
    assert verify_password(PASSWORD, stored_hash(user_id))
    assert audit_events(user_id) == []


def test_login_keeps_a_legacy_short_password_hash(credential_client):
    user_id = account()
    old = superseded_hash("short-pw")
    store_hash(user_id, old)

    response = sign_in(credential_client, password="short-pw")

    assert response.status_code == 200, response.text
    assert stored_hash(user_id) == old


def test_logout_revokes_the_presented_family_once(credential_client):
    user_id = account()
    token = _signed_in(credential_client)

    response = credential_client.post(LOGOUT)

    assert (response.status_code, response.content) == (204, b"")
    cleared = cookie_headers(response)
    assert cleared.keys() == {"fermplot_access", "fermplot_refresh"}
    assert all('=""' in header and "max-age=0" in header.lower() for header in cleared.values())
    assert "path=/api/auth" in cleared["fermplot_refresh"].lower()
    assert not credential_client.cookies
    assert [family.revoked_reason for family in families(user_id)] == ["logout"]

    before = credential_state()
    credential_client.cookies.set("fermplot_refresh", token)
    assert credential_client.post(LOGOUT).status_code == 204
    assert credential_state() == before


def test_purge_deletes_the_signed_out_session_and_keeps_the_live_session(credential_client):
    user_id = account()
    _signed_in(credential_client)
    assert credential_client.post(LOGOUT).status_code == 204
    _signed_in(credential_client)
    signed_out, live = families(user_id)
    assert signed_out.revoked_at is not None

    purge_once(SessionLocal)

    assert [family.id for family in families(user_id)] == [live.id]


def test_refresh_replay_past_grace_commits_reuse_revocation(credential_client):
    user_id = account()
    first = _signed_in(credential_client)
    [opened] = families(user_id)

    response = refresh_with(credential_client, first)

    assert response.status_code == 200, response.text
    assert response.json()["email"] == "ada@example.com"
    assert assert_session_cookies(response) != first
    [rotated] = families(user_id)
    assert (rotated.id, rotated.previous_token_id) == (opened.id, opened.current_token_id)
    assert rotated.revoked_at is None

    _age_family(rotated.id, rotated=ROTATION_GRACE + timedelta(seconds=5))
    assert coded(refresh_with(credential_client, first)) == INVALID_REFRESH
    assert [family.revoked_reason for family in families(user_id)] == ["reuse_detected"]


def test_refresh_of_a_family_the_account_cannot_use_writes_nothing(credential_client):
    victim = account()
    intruder = account("mallory@example.com")
    token = _signed_in(credential_client)
    [family] = families(victim)
    revoked = commit_session(intruder, revoked_reason="logout")
    [ended] = families(intruder)
    before = credential_state()

    for refused in (
        issue_refresh_token(intruder, session_id=family.id, token_id=family.current_token_id),
        issue_refresh_token(victim, session_id=uuid4(), token_id=uuid4().hex),
        issue_refresh_token(intruder, session_id=revoked, token_id=ended.current_token_id),
    ):
        response = refresh_with(credential_client, refused)
        assert coded(response) == INVALID_REFRESH
        assert response.headers["WWW-Authenticate"] == "Bearer"
        cleared = cookie_headers(response)
        assert cleared.keys() == {"fermplot_access", "fermplot_refresh"}
        assert all("max-age=0" in header.lower() for header in cleared.values())
        assert credential_state() == before

    with SessionLocal() as db:
        db.execute(update(User).where(User.id == victim).values(is_active=False))
        db.commit()
    before = credential_state()
    assert coded(refresh_with(credential_client, token)) == INVALID_REFRESH
    assert credential_state() == before


def _request_access(client, email: str = "grace@example.com"):
    return client.post(REQUEST_ACCESS, json={"email": email, "display_name": "Grace Hopper"})


def _requests() -> list[tuple[str, str]]:
    with SessionLocal() as db:
        rows = db.execute(
            select(AccessRequest.email, AccessRequest.status).order_by(AccessRequest.created_at)
        )
        return [tuple(row) for row in rows]


def test_request_access_records_one_pending_row(credential_client, mail, monkeypatch):
    monkeypatch.setenv("ACCESS_REQUEST_NOTIFY_TO", "admin@example.com")

    response = credential_client.post(
        REQUEST_ACCESS, json={"email": "  Grace@Example.COM ", "display_name": " Grace Hopper "}
    )

    assert response.json() == {"status": "received"}
    assert _requests() == [("grace@example.com", "pending")]
    notification = mail.call_args.kwargs
    assert notification["to"] == "admin@example.com"
    assert "Grace Hopper" in notification["subject"]
    assert "https://beta.example/admin/access-requests" in notification["text"]


def test_request_access_survives_a_failed_notification(credential_client, mail):
    mail.return_value = False

    response = _request_access(credential_client)

    assert response.status_code == 202
    assert _requests() == [("grace@example.com", "pending")]


@pytest.mark.parametrize("holder", ["pending_request", "account"])
def test_request_access_for_a_known_address_writes_nothing(credential_client, mail, holder):
    if holder == "account":
        account("grace@example.com")
    else:
        commit_access_request(email="grace@example.com")
    before = credential_state()

    response = _request_access(credential_client)

    assert response.status_code == 202, response.text
    assert credential_state() == before
    mail.assert_not_called()


def test_request_access_after_a_decline_opens_a_new_request(credential_client, mail):
    commit_access_request(email="grace@example.com", status="declined")

    response = _request_access(credential_client)

    assert response.status_code == 202
    assert sorted(_requests()) == [
        ("grace@example.com", "declined"),
        ("grace@example.com", "pending"),
    ]


@EACH_RECOVERY
def test_recovery_link_replaces_the_password_once(credential_client, kind):
    user_id = account()
    commit_membership(user_id, commit_workspace("lab", "Lab"), "scientist")
    older = commit_session(user_id)
    token = recovery_token(kind, user_id)
    password_hash = stored_hash(user_id)
    assert password_hash is not None
    issue = {"invite": issue_invite_token, "password_reset": issue_password_reset_token}[kind]
    expired = issue(
        user_id,
        password_fingerprint=short_fingerprint(password_hash.encode()),
        link_generation=0,
        ttl=timedelta(seconds=-1),
    )
    before = credential_state()
    for link, password, refusal in (
        (token, "short", (422, "password_policy")),
        (expired, REPLACEMENT, (400, RECOVERY[kind].refusal)),
    ):
        response = redeem(credential_client, kind, link, password=password)
        assert coded(response) == refusal
        assert cookie_headers(response) == {}
        assert credential_state() == before

    response = redeem(credential_client, kind, token)

    assert response.status_code == 200, response.text
    assert (response.json()["email"], response.json()["active_workspace"]["slug"]) == (
        "ada@example.com",
        "lab",
    )
    assert_session_cookies(response)
    assert verify_password(REPLACEMENT, stored_hash(user_id))
    reasons = {family.id: family.revoked_reason for family in families(user_id)}
    assert reasons.pop(older) == "password_changed"
    assert list(reasons.values()) == [None]
    assert audit_events(user_id) == [RECOVERY[kind].event]
    with SessionLocal() as db:
        row = db.scalars(select(AuditLog).where(AuditLog.target_id == str(user_id))).one()
    assert (row.actor, row.action, row.target_type) == ("Ada Lovelace", "update", "user")
    assert row.after_json["password_set"] is True
    assert "password_hash" not in row.after_json

    credential_client.cookies.clear()
    before = credential_state()
    response = redeem(credential_client, kind, token, password=f"{REPLACEMENT}-again")
    assert coded(response) == (400, RECOVERY[kind].refusal)
    assert cookie_headers(response) == {}
    assert credential_state() == before
