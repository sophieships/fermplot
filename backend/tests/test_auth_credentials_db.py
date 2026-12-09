"""Sign-in, sign-out and refresh on PostgreSQL: answers, cookies and the rows they leave."""

from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select, update

from app.core.auth import ROTATION_GRACE
from app.core.digests import short_fingerprint
from app.core.passwords import verify_password
from app.core.tokens import (
    TokenType,
    decode_token,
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
    live_families,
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


@pytest.mark.core
def test_login_opens_one_family_and_sets_only_the_two_session_cookies(credential_client):
    user_id = account()

    response = sign_in(credential_client)

    assert response.status_code == 200, response.text
    assert response.json()["email"] == "ada@example.com"
    names = [header.split("=", 1)[0] for header in response.headers.get_list("set-cookie")]
    assert sorted(names) == ["fermplot_access", "fermplot_refresh"]
    assert_session_cookies(response)
    [family] = families(user_id)
    assert family.revoked_at is None
    assert audit_events(user_id) == []


@pytest.mark.parametrize("case", ["wrong_password", "unknown_email", "inactive", "passwordless"])
def test_login_refusals_write_nothing(credential_client, case):
    user_id = account(is_active=case != "inactive")
    if case == "passwordless":
        store_hash(user_id, None)
    before = credential_state()
    email = "nobody@example.com" if case == "unknown_email" else "ada@example.com"
    password = "not-the-suite-password" if case == "wrong_password" else PASSWORD

    response = sign_in(credential_client, email, password)

    assert coded(response) == INVALID_CREDENTIALS
    assert cookie_headers(response) == {}
    assert credential_state() == before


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


def test_logout_revokes_the_presented_family(credential_client):
    user_id = account()
    _signed_in(credential_client)

    response = credential_client.post(LOGOUT)

    assert response.status_code == 204
    assert {name: header.split(";")[0] for name, header in cookie_headers(response).items()} == {
        "fermplot_access": 'fermplot_access=""',
        "fermplot_refresh": 'fermplot_refresh=""',
    }
    assert [family.revoked_reason for family in families(user_id)] == ["logout"]


def test_logout_without_a_live_family_writes_nothing(credential_client):
    user_id = account()
    token = _signed_in(credential_client)
    assert credential_client.post(LOGOUT).status_code == 204
    before = credential_state()

    credential_client.cookies.set("fermplot_refresh", token)
    response = credential_client.post(LOGOUT)

    assert response.status_code == 204
    assert credential_state() == before
    assert [family.revoked_reason for family in families(user_id)] == ["logout"]


@pytest.mark.core
def test_purge_deletes_the_signed_out_session_and_keeps_the_live_session(credential_client):
    user_id = account()
    _signed_in(credential_client)
    assert credential_client.post(LOGOUT).status_code == 204
    _signed_in(credential_client)
    signed_out, live = families(user_id)
    assert signed_out.revoked_at is not None

    purge_once(SessionLocal)

    assert [family.id for family in families(user_id)] == [live.id]


def test_refresh_rotates_the_family(credential_client):
    user_id = account()
    first = _signed_in(credential_client)
    [family] = families(user_id)

    response = refresh_with(credential_client, first)

    assert response.status_code == 200, response.text
    assert response.json()["email"] == "ada@example.com"
    successor = assert_session_cookies(response)
    assert successor != first
    [rotated] = families(user_id)
    assert rotated.id == family.id
    assert rotated.previous_token_id == family.current_token_id
    assert rotated.revoked_at is None


def test_refresh_within_grace_returns_the_current_token(credential_client):
    user_id = account()
    first = _signed_in(credential_client)
    current = assert_session_cookies(refresh_with(credential_client, first))

    response = refresh_with(credential_client, first)

    assert response.status_code == 200, response.text
    answered = decode_token(assert_session_cookies(response), TokenType.REFRESH)
    expected = decode_token(current, TokenType.REFRESH)
    assert (answered.session_id, answered.token_id) == (expected.session_id, expected.token_id)
    assert len(live_families(user_id)) == 1


def test_refresh_replay_past_grace_commits_reuse_revocation(credential_client):
    user_id = account()
    first = _signed_in(credential_client)
    assert refresh_with(credential_client, first).status_code == 200
    [family] = families(user_id)
    _age_family(family.id, rotated=ROTATION_GRACE + timedelta(seconds=5))

    response = refresh_with(credential_client, first)

    assert coded(response) == INVALID_REFRESH
    assert [family.revoked_reason for family in families(user_id)] == ["reuse_detected"]


def test_refresh_past_the_lifetime_cap_commits_the_revocation(credential_client, demo_account):
    response = credential_client.post("/api/auth/demo")
    token = assert_session_cookies(response)
    [family] = families(demo_account)
    _age_family(family.id, created=timedelta(days=2))

    response = refresh_with(credential_client, token)

    assert coded(response) == INVALID_REFRESH
    assert [family.revoked_reason for family in families(demo_account)] == ["lifetime_exceeded"]


def test_refresh_of_an_inactive_account_with_a_live_family(credential_client):
    user_id = account()
    token = _signed_in(credential_client)
    with SessionLocal() as db:
        db.execute(update(User).where(User.id == user_id).values(is_active=False))
        db.commit()
    before = credential_state()
    [family] = families(user_id)

    response = refresh_with(credential_client, token)

    assert coded(response) == INVALID_REFRESH
    assert credential_state() == before
    assert [row.current_token_id for row in families(user_id)] == [family.current_token_id]


def test_refresh_of_a_foreign_family_leaves_it_live(credential_client):
    intruder = account("mallory@example.com")
    victim = account()
    _signed_in(credential_client)
    [family] = families(victim)
    before = credential_state()
    forged = issue_refresh_token(intruder, session_id=family.id, token_id=family.current_token_id)

    response = refresh_with(credential_client, forged)

    assert coded(response) == INVALID_REFRESH
    assert credential_state() == before
    assert families(intruder) == []


def test_refresh_of_an_unknown_family_writes_nothing(credential_client):
    user_id = account()
    before = credential_state()

    response = refresh_with(
        credential_client, issue_refresh_token(user_id, session_id=uuid4(), token_id=uuid4().hex)
    )

    assert coded(response) == INVALID_REFRESH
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
def test_recovery_replaces_the_password_and_revokes_older_families(credential_client, kind):
    user_id = account()
    commit_membership(user_id, commit_workspace("lab", "Lab"), "scientist")
    older = commit_session(user_id)
    token = recovery_token(kind, user_id)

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


@EACH_RECOVERY
def test_recovery_weak_password_writes_nothing(credential_client, kind):
    user_id = account()
    token = recovery_token(kind, user_id)
    before = credential_state()

    response = redeem(credential_client, kind, token, password="short")

    assert coded(response) == (422, "password_policy")
    assert cookie_headers(response) == {}
    assert credential_state() == before


@EACH_RECOVERY
def test_recovery_used_token_is_refused(credential_client, kind):
    user_id = account()
    token = recovery_token(kind, user_id)
    assert redeem(credential_client, kind, token).status_code == 200
    credential_client.cookies.clear()
    before = credential_state()

    response = redeem(credential_client, kind, token, password=f"{REPLACEMENT}-again")

    assert coded(response) == (400, RECOVERY[kind].refusal)
    assert cookie_headers(response) == {}
    assert credential_state() == before


@EACH_RECOVERY
def test_credential_replacement_commits_with_exactly_one_identity_audit_row(
    credential_client, kind
):
    user_id = account()
    token = recovery_token(kind, user_id)
    assert redeem(credential_client, kind, token, password="short").status_code == 422
    assert audit_events(user_id) == []

    assert redeem(credential_client, kind, token).status_code == 200

    assert audit_events(user_id) == [RECOVERY[kind].event]
    with SessionLocal() as db:
        row = db.scalars(select(AuditLog).where(AuditLog.target_id == str(user_id))).one()
    assert (row.actor, row.action, row.target_type) == ("Ada Lovelace", "update", "user")
    assert row.after_json["password_set"] is True
    assert "password_hash" not in row.after_json


@EACH_RECOVERY
def test_recovery_expired_token_is_refused(credential_client, kind):
    user_id = account()
    issue = {"invite": issue_invite_token, "password_reset": issue_password_reset_token}[kind]
    token = issue(
        user_id,
        password_fingerprint=short_fingerprint(stored_hash(user_id).encode()),
        link_generation=0,
        ttl=timedelta(seconds=-1),
    )
    before = credential_state()

    response = redeem(credential_client, kind, token)

    assert coded(response) == (400, RECOVERY[kind].refusal)
    assert credential_state() == before
