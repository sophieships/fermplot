"""Tests for self-service password reset: the link, what it may do, and the endpoints."""

from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.api.endpoints.auth import JWT_REFRESH_COOKIE
from app.core.auth import JWT_ACCESS_COOKIE
from app.core.passwords import hash_password, verify_password
from app.core.rate_limit import limiter
from app.core.tokens import (
    TokenType,
    decode_token,
    issue_invite_token,
    issue_password_reset_token,
    password_fingerprint,
)
from app.db.database import get_db
from app.main import app
from app.models.domain import User, UserSession, Workspace, WorkspaceMembership
from app.services.password_reset import (
    InvalidPasswordResetError,
    issue_password_reset,
    resolve_password_reset,
)
from tests.test_users_api import ROLE_IDS, FakeIdentityDB

PASSWORD = "a-perfectly-good-password"
SENT = "app.core.mail.send_email"


def _user(
    email: str = "ada@example.com",
    password_hash: str | None = "$argon2id$stored",
    is_active: bool = True,
) -> User:
    return User(
        id=uuid4(),
        email=email,
        display_name="Ada Lovelace",
        password_hash=password_hash,
        is_active=is_active,
    )


@pytest.fixture(autouse=True)
def _session_mode(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    monkeypatch.setenv("AUTH_MODE", "jwt")
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("JWT_SECRET", "password-reset-suite-secret-of-enough-length")
    monkeypatch.setenv("EMAIL_BACKEND", "console")
    monkeypatch.setenv("PUBLIC_APP_URL", "https://beta.example")


@pytest.fixture(autouse=True)
def _rate_limiter_disabled():
    previous = limiter.enabled
    limiter.enabled = False
    yield
    limiter.enabled = previous


# --- service -----------------------------------------------------------------


def test_issue_password_reset_binds_the_current_credential_for_an_hour():
    """Should mint a reset token whose fingerprint is the account's current hash."""
    user = _user()

    issued = issue_password_reset(user)

    resolved = resolve_password_reset(FakeIdentityDB(users=[user]), issued.token)
    assert resolved is user
    # `iat` is whole seconds, so the reported expiry may lead the claim by <1 s.
    claims = decode_token(issued.token, TokenType.PASSWORD_RESET)
    assert claims.expires_at - claims.issued_at == timedelta(hours=1)
    assert abs(issued.expires_at - claims.expires_at) < timedelta(seconds=2)


def test_resolve_password_reset_refuses_a_used_link():
    """Should refuse a token once the password it was bound to has changed."""
    user = _user()
    issued = issue_password_reset(user)
    user.password_hash = hash_password(PASSWORD)

    with pytest.raises(InvalidPasswordResetError):
        resolve_password_reset(FakeIdentityDB(users=[user]), issued.token)


def test_resolve_password_reset_refuses_an_inactive_account():
    """Should refuse a reset for a deactivated account even when the token is fresh."""
    user = _user(is_active=False)
    issued = issue_password_reset(user)

    with pytest.raises(InvalidPasswordResetError):
        resolve_password_reset(FakeIdentityDB(users=[user]), issued.token)


def test_resolve_password_reset_refuses_an_unknown_account():
    """Should refuse a token that names no account at all."""
    token = issue_password_reset_token(uuid4(), password_fingerprint=password_fingerprint(None))

    with pytest.raises(InvalidPasswordResetError):
        resolve_password_reset(FakeIdentityDB(users=[]), token)


def test_resolve_password_reset_refuses_an_invite_token():
    """Should not let an invite link complete a reset, or a reset link accept an invite."""
    user = _user(password_hash=None)
    invite = issue_invite_token(user.id, password_fingerprint=password_fingerprint(None))

    with pytest.raises(InvalidPasswordResetError):
        resolve_password_reset(FakeIdentityDB(users=[user]), invite)


def test_resolve_password_reset_refuses_an_expired_token():
    """Should refuse a token past its lifetime."""
    user = _user()
    token = issue_password_reset_token(
        user.id,
        password_fingerprint=password_fingerprint(user.password_hash),
        ttl=timedelta(seconds=-1),
    )

    with pytest.raises(InvalidPasswordResetError):
        resolve_password_reset(FakeIdentityDB(users=[user]), token)


def test_issue_password_reset_works_for_an_account_without_a_password():
    """Should let someone who lost their invite recover through the reset door."""
    user = _user(password_hash=None)

    issued = issue_password_reset(user)

    assert resolve_password_reset(FakeIdentityDB(users=[user]), issued.token) is user


# --- endpoints ---------------------------------------------------------------


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _as_public(db: FakeIdentityDB) -> None:
    app.dependency_overrides[get_db] = lambda: db


def test_forgot_password_mails_a_link_to_a_known_active_account(client: TestClient):
    """Should answer 202 and queue one mail to the account's own address."""
    user = _user()
    _as_public(FakeIdentityDB(users=[user]))

    with patch(SENT, return_value=True) as send:
        response = client.post("/api/auth/forgot-password", json={"email": "  Ada@Example.COM "})

    assert response.status_code == 202
    assert response.json() == {"status": "received"}
    send.assert_called_once()
    kwargs = send.call_args.kwargs
    assert kwargs["to"] == "ada@example.com"
    assert kwargs["subject"] == "Reset your FermPlot password"
    assert "https://beta.example/reset-password?token=" in kwargs["text"]
    # The link in the mail is a live reset for exactly this account.
    token = kwargs["text"].split("reset-password?token=")[1].split()[0]
    assert resolve_password_reset(FakeIdentityDB(users=[user]), token) is user


@pytest.mark.parametrize(
    "users",
    [
        pytest.param([], id="unknown address"),
        pytest.param([_user(is_active=False)], id="deactivated account"),
    ],
)
def test_forgot_password_answers_202_and_sends_nothing_for_unusable_addresses(
    client: TestClient, users: list[User]
):
    """Should look identical to a hit from the outside, with no mail behind it."""
    _as_public(FakeIdentityDB(users=users))

    with patch(SENT, return_value=True) as send:
        response = client.post("/api/auth/forgot-password", json={"email": "ada@example.com"})

    assert response.status_code == 202
    assert response.json() == {"status": "received"}
    send.assert_not_called()


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({}, id="no email"),
        pytest.param({"email": "not-an-address"}, id="not an address"),
        pytest.param({"email": "ada@example.com", "extra": 1}, id="unknown field"),
    ],
)
def test_forgot_password_refuses_a_malformed_body(client: TestClient, payload: dict):
    """Should 422 before touching the identity store."""
    _as_public(FakeIdentityDB())

    with patch(SENT, return_value=True) as send:
        response = client.post("/api/auth/forgot-password", json=payload)

    assert response.status_code == 422
    send.assert_not_called()


def test_forgot_password_refuses_a_cross_origin_browser_request(client: TestClient):
    """Should apply the same origin check as every other cookie-adjacent POST."""
    _as_public(FakeIdentityDB(users=[_user()]))

    response = client.post(
        "/api/auth/forgot-password",
        json={"email": "ada@example.com"},
        headers={"Origin": "https://evil.example"},
    )

    assert response.status_code == 403
    assert response.json()["detail"] == {"code": "untrusted_origin"}


def test_get_password_reset_previews_the_account(client: TestClient):
    """Should name the account a fresh reset link is for."""
    user = _user()
    _as_public(FakeIdentityDB(users=[user]))
    reset = issue_password_reset(user)

    response = client.get("/api/auth/password-reset", params={"token": reset.token})

    assert response.status_code == 200
    assert response.json() == {"email": "ada@example.com", "display_name": "Ada Lovelace"}


def test_get_password_reset_refuses_a_bad_token(client: TestClient):
    """Should 400 invalid_password_reset for a token that is not a live reset."""
    user = _user()
    _as_public(FakeIdentityDB(users=[user]))
    invite = issue_invite_token(user.id, password_fingerprint=password_fingerprint(None))

    for token in ("garbage", invite):
        response = client.get("/api/auth/password-reset", params={"token": token})
        assert response.status_code == 400
        assert response.json()["detail"] == {"code": "invalid_password_reset"}


def test_reset_password_sets_the_password_and_signs_in(client: TestClient):
    """Should store a verifiable hash, set both cookies, return the principal, and retire the link."""
    user = _user()
    workspace = Workspace(id=uuid4(), slug="lab", name="Lab", status="active")
    db = FakeIdentityDB(
        users=[user],
        workspaces=[workspace],
        memberships=[
            WorkspaceMembership(
                id=uuid4(),
                workspace_id=workspace.id,
                user_id=user.id,
                role_id=ROLE_IDS["admin"],
                is_active=True,
            )
        ],
    )
    _as_public(db)
    reset = issue_password_reset(user)

    response = client.post(
        "/api/auth/password-reset", json={"token": reset.token, "password": PASSWORD}
    )

    assert response.status_code == 200, response.text
    assert verify_password(PASSWORD, user.password_hash)
    assert db.committed == 1
    body = response.json()
    assert body["id"] == str(user.id)
    assert body["email"] == "ada@example.com"
    assert body["active_workspace"]["slug"] == "lab"
    assert JWT_ACCESS_COOKIE in response.cookies
    assert JWT_REFRESH_COOKIE in response.cookies
    # Recorded in the audit chain, by the person who did it, hash never included.
    [row] = db.audit_rows
    assert row["actor"] == "Ada Lovelace"
    assert (row["action"], row["target_type"], row["target_id"]) == (
        "update",
        "user",
        str(user.id),
    )
    assert row["after_json"]["event"] == "password_reset"
    assert "password_hash" not in row["after_json"]

    # The same link is dead now: the password it was bound to is gone.
    replay = client.post(
        "/api/auth/password-reset", json={"token": reset.token, "password": PASSWORD}
    )
    assert replay.status_code == 400
    assert replay.json()["detail"] == {"code": "invalid_password_reset"}


def test_reset_password_ends_every_older_session_and_starts_one(client: TestClient):
    """Should revoke the families opened under the old password and sign in on a new one."""
    user = _user()
    stale = UserSession(id=uuid4(), user_id=user.id, current_token_id="stale")
    db = FakeIdentityDB(users=[user])
    db.tables[UserSession] = [stale]
    _as_public(db)
    reset = issue_password_reset(user)

    response = client.post(
        "/api/auth/password-reset", json={"token": reset.token, "password": PASSWORD}
    )

    assert response.status_code == 200, response.text
    assert stale.revoked_reason == "password_changed"
    [session] = [s for s in db.tables[UserSession] if s.revoked_at is None]
    claims = decode_token(response.cookies[JWT_REFRESH_COOKIE], TokenType.REFRESH)
    assert claims.session_id == session.id
    assert claims.token_id == session.current_token_id


def test_reset_password_refuses_a_weak_password_and_keeps_the_link_usable(client: TestClient):
    """Should 422 password_policy and leave both the password and the link as they were."""
    user = _user()
    db = FakeIdentityDB(users=[user])
    _as_public(db)
    reset = issue_password_reset(user)

    response = client.post(
        "/api/auth/password-reset", json={"token": reset.token, "password": "short"}
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "password_policy"
    assert user.password_hash == "$argon2id$stored"
    assert db.committed == 0
    assert client.get("/api/auth/password-reset", params={"token": reset.token}).status_code == 200


def test_reset_password_refuses_an_expired_token(client: TestClient):
    """Should 400 for a link past its hour."""
    user = _user()
    _as_public(FakeIdentityDB(users=[user]))
    token = issue_password_reset_token(
        user.id,
        password_fingerprint=password_fingerprint(user.password_hash),
        ttl=timedelta(seconds=-1),
    )

    response = client.post("/api/auth/password-reset", json={"token": token, "password": PASSWORD})

    assert response.status_code == 400
    assert response.json()["detail"] == {"code": "invalid_password_reset"}
    assert user.password_hash == "$argon2id$stored"


def test_reset_password_refuses_a_cross_origin_browser_request(client: TestClient):
    """Should refuse before reading the token."""
    user = _user()
    _as_public(FakeIdentityDB(users=[user]))
    reset = issue_password_reset(user)

    response = client.post(
        "/api/auth/password-reset",
        json={"token": reset.token, "password": PASSWORD},
        headers={"Origin": "https://evil.example"},
    )

    assert response.status_code == 403
    assert user.password_hash == "$argon2id$stored"


def test_password_reset_routes_need_session_mode(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    """Should 503 when the deployment could never read the cookies it would set."""
    monkeypatch.setenv("AUTH_MODE", "api_key")
    monkeypatch.setenv("API_KEY_HASH", "0" * 64)
    user = _user()
    _as_public(FakeIdentityDB(users=[user]))
    reset = issue_password_reset(user)

    assert (
        client.post("/api/auth/forgot-password", json={"email": user.email}).status_code == 503
    )
    assert client.get("/api/auth/password-reset", params={"token": reset.token}).status_code == 503
    assert (
        client.post(
            "/api/auth/password-reset", json={"token": reset.token, "password": PASSWORD}
        ).status_code
        == 503
    )
