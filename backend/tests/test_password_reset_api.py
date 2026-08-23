"""Tests for self-service password reset: the link, what it may do, and the endpoints."""

from datetime import timedelta
from uuid import uuid4

import pytest

from app.core.passwords import hash_password
from app.core.rate_limit import limiter
from app.core.tokens import (
    TokenType,
    decode_token,
    issue_invite_token,
    issue_password_reset_token,
    password_fingerprint,
)
from app.models.domain import User
from app.services.password_reset import (
    InvalidPasswordResetError,
    issue_password_reset,
    resolve_password_reset,
)
from tests.test_users_api import FakeIdentityDB

PASSWORD = "a-perfectly-good-password"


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
