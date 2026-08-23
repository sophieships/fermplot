"""Tests for signed session tokens."""

import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import jwt
import pytest

from app.core import tokens
from app.core.tokens import (
    ALGORITHM,
    InvalidToken,
    TokenType,
    decode_token,
    issue_access_token,
    issue_invite_token,
    issue_password_reset_token,
    issue_refresh_token,
    password_fingerprint,
)

SECRET = "test-signing-secret-of-sufficient-length"


@pytest.fixture(autouse=True)
def jwt_secret(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("JWT_SECRET", SECRET)


def test_access_token_round_trip():
    """Should return the subject and type it was issued with."""
    principal_id = uuid4()

    claims = decode_token(issue_access_token(principal_id), TokenType.ACCESS)

    assert claims.subject == principal_id
    assert claims.token_type is TokenType.ACCESS
    assert claims.token_id
    assert claims.expires_at > claims.issued_at


def test_refresh_token_round_trip():
    """Should issue refresh tokens that decode as refresh tokens."""
    principal_id = uuid4()

    claims = decode_token(issue_refresh_token(principal_id, session_id=uuid4()), TokenType.REFRESH)

    assert claims.subject == principal_id
    assert claims.token_type is TokenType.REFRESH


def test_tokens_are_unique_per_issue():
    """Should give every token its own ID so revocation can address one token."""
    principal_id = uuid4()

    first = decode_token(issue_access_token(principal_id), TokenType.ACCESS)
    second = decode_token(issue_access_token(principal_id), TokenType.ACCESS)

    assert first.token_id != second.token_id


def test_default_ttls_apply():
    """Should default to 15-minute access and 14-day refresh lifetimes."""
    principal_id = uuid4()

    access = decode_token(issue_access_token(principal_id), TokenType.ACCESS)
    refresh = decode_token(issue_refresh_token(principal_id, session_id=uuid4()), TokenType.REFRESH)

    assert access.expires_at - access.issued_at == timedelta(minutes=15)
    assert refresh.expires_at - refresh.issued_at == timedelta(days=14)


def test_ttls_are_overridable_by_environment(monkeypatch: pytest.MonkeyPatch):
    """Should honour the TTL environment overrides."""
    monkeypatch.setenv("JWT_ACCESS_TTL_SECONDS", "60")
    monkeypatch.setenv("JWT_REFRESH_TTL_SECONDS", "120")
    principal_id = uuid4()

    access = decode_token(issue_access_token(principal_id), TokenType.ACCESS)
    refresh = decode_token(issue_refresh_token(principal_id, session_id=uuid4()), TokenType.REFRESH)

    assert access.expires_at - access.issued_at == timedelta(seconds=60)
    assert refresh.expires_at - refresh.issued_at == timedelta(seconds=120)


@pytest.mark.parametrize("raw_ttl", ["0", "-1", "fifteen"])
def test_unusable_ttl_override_is_refused(monkeypatch: pytest.MonkeyPatch, raw_ttl: str):
    """Should refuse a TTL override that is not a positive number of seconds."""
    monkeypatch.setenv("JWT_ACCESS_TTL_SECONDS", raw_ttl)

    with pytest.raises(RuntimeError, match="JWT_ACCESS_TTL_SECONDS"):
        issue_access_token(uuid4())


def test_expired_token_is_rejected():
    """Should reject a token whose expiry has passed."""
    expired = issue_access_token(uuid4(), ttl=timedelta(seconds=-1))

    with pytest.raises(InvalidToken):
        decode_token(expired, TokenType.ACCESS)


def test_access_token_is_rejected_where_a_refresh_is_expected():
    """Should refuse to accept one token flavour in place of the other."""
    access = issue_access_token(uuid4())

    with pytest.raises(InvalidToken, match="refresh"):
        decode_token(access, TokenType.REFRESH)


def test_token_signed_with_another_secret_is_rejected(monkeypatch: pytest.MonkeyPatch):
    """Should reject a token whose signature does not match the configured secret."""
    forged = jwt.encode(
        {
            "sub": str(uuid4()),
            "typ": "access",
            "iat": datetime.now(UTC),
            "exp": datetime.now(UTC) + timedelta(minutes=5),
            "jti": "forged",
        },
        "a-different-secret-of-sufficient-length",
        algorithm=ALGORITHM,
    )

    with pytest.raises(InvalidToken):
        decode_token(forged, TokenType.ACCESS)


def test_tampered_token_is_rejected():
    """Should reject a token whose payload was edited after signing."""
    raw = issue_access_token(uuid4())
    header, payload, signature = raw.split(".")
    tampered = f"{header}.{payload[:-2]}xy.{signature}"

    with pytest.raises(InvalidToken):
        decode_token(tampered, TokenType.ACCESS)


def test_malformed_token_is_rejected():
    """Should reject a value that is not a JWT at all."""
    with pytest.raises(InvalidToken):
        decode_token("not-a-token", TokenType.ACCESS)


def test_token_missing_required_claims_is_rejected():
    """Should reject a correctly signed token that omits required claims."""
    thin = jwt.encode({"sub": str(uuid4()), "typ": "access"}, SECRET, algorithm=ALGORITHM)

    with pytest.raises(InvalidToken):
        decode_token(thin, TokenType.ACCESS)


def test_token_with_a_non_uuid_subject_is_rejected():
    """Should reject a token whose subject cannot name a principal."""
    forged = jwt.encode(
        {
            "sub": "not-a-uuid",
            "typ": "access",
            "iat": datetime.now(UTC),
            "exp": datetime.now(UTC) + timedelta(minutes=5),
            "jti": "abc",
        },
        SECRET,
        algorithm=ALGORITHM,
    )

    with pytest.raises(InvalidToken, match="subject"):
        decode_token(forged, TokenType.ACCESS)


def test_missing_secret_raises_naming_the_variable(monkeypatch: pytest.MonkeyPatch):
    """Should refuse to issue or verify tokens without a configured secret."""
    monkeypatch.delenv("JWT_SECRET", raising=False)

    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        issue_access_token(uuid4())


def test_short_secret_is_refused(monkeypatch: pytest.MonkeyPatch):
    """Should refuse a secret shorter than the HMAC-SHA256 digest length."""
    monkeypatch.setenv("JWT_SECRET", "a" * (tokens.MIN_SECRET_LENGTH - 1))

    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        issue_access_token(uuid4())


@pytest.mark.parametrize(
    ("environment", "expected"),
    [
        ({"JWT_SECRET": ""}, "JWT_SECRET"),
        ({"JWT_SECRET": SECRET, "JWT_ACCESS_TTL_SECONDS": "15m"}, "JWT_ACCESS_TTL_SECONDS"),
    ],
)
def test_importing_in_jwt_mode_refuses_an_unusable_configuration(
    environment: dict[str, str],
    expected: str,
):
    """Should refuse to start a JWT deployment whose token settings cannot work.

    Runs in a subprocess rather than reloading the module: a reload rebinds
    InvalidToken to a new class object, and app.core.auth holds the old one,
    which silently breaks every 401 path for the rest of the session.
    """
    child_environment = {
        **{name: value for name, value in os.environ.items() if not name.startswith("JWT_")},
        "AUTH_MODE": "jwt",
        **environment,
    }

    completed = subprocess.run(
        [sys.executable, "-c", "import app.core.tokens"],
        cwd=Path(__file__).resolve().parents[1],
        env=child_environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode != 0
    assert expected in completed.stderr


def test_invite_token_round_trip_carries_the_password_fingerprint():
    """Should return the subject and the fingerprint it was issued with."""
    principal_id = uuid4()
    fingerprint = password_fingerprint(None)

    claims = decode_token(
        issue_invite_token(principal_id, password_fingerprint=fingerprint),
        TokenType.INVITE,
    )

    assert claims.subject == principal_id
    assert claims.token_type is TokenType.INVITE
    assert claims.password_fingerprint == fingerprint
    assert claims.expires_at - claims.issued_at == timedelta(days=7)


def test_invite_token_is_not_a_session_token():
    """Should refuse an invite token where an access or refresh token is expected."""
    token = issue_invite_token(uuid4(), password_fingerprint=password_fingerprint(None))

    with pytest.raises(InvalidToken):
        decode_token(token, TokenType.ACCESS)
    with pytest.raises(InvalidToken):
        decode_token(token, TokenType.REFRESH)


def test_session_token_is_not_an_invite():
    """Should refuse an access token where an invite is expected."""
    with pytest.raises(InvalidToken):
        decode_token(issue_access_token(uuid4()), TokenType.INVITE)


def test_invite_without_a_fingerprint_claim_is_rejected():
    """Should refuse an invite-typed token that carries no fingerprint.

    Such a token can only come from outside this module; accepting it would
    let a signed-but-unbound invite bypass the single-use check.
    """
    now = datetime.now(UTC)
    payload = {
        "sub": str(uuid4()),
        "typ": TokenType.INVITE.value,
        "iat": now,
        "exp": now + timedelta(hours=1),
        "jti": "x",
    }
    token = jwt.encode(payload, SECRET, algorithm=ALGORITHM)

    with pytest.raises(InvalidToken):
        decode_token(token, TokenType.INVITE)


def test_password_fingerprint_changes_with_the_hash():
    """Should fingerprint a never-set credential differently from a set one."""
    assert password_fingerprint(None) == password_fingerprint("")
    assert password_fingerprint(None) != password_fingerprint("$argon2id$stored")
    assert len(password_fingerprint("$argon2id$stored")) == 16


def test_invite_ttl_is_configurable(monkeypatch: pytest.MonkeyPatch):
    """Should honour JWT_INVITE_TTL_SECONDS."""
    monkeypatch.setenv("JWT_INVITE_TTL_SECONDS", "60")

    claims = decode_token(
        issue_invite_token(uuid4(), password_fingerprint=password_fingerprint(None)),
        TokenType.INVITE,
    )

    assert claims.expires_at - claims.issued_at == timedelta(seconds=60)


def test_password_reset_token_round_trip_carries_the_password_fingerprint():
    """Should return the subject, the fingerprint, and the one-hour default lifetime."""
    principal_id = uuid4()
    fingerprint = password_fingerprint("$argon2id$stored")

    claims = decode_token(
        issue_password_reset_token(principal_id, password_fingerprint=fingerprint),
        TokenType.PASSWORD_RESET,
    )

    assert claims.subject == principal_id
    assert claims.token_type is TokenType.PASSWORD_RESET
    assert claims.password_fingerprint == fingerprint
    assert claims.expires_at - claims.issued_at == timedelta(hours=1)


def test_password_reset_token_is_neither_a_session_nor_an_invite():
    """Should refuse a reset token everywhere else: a reset link must not accept an invite."""
    token = issue_password_reset_token(
        uuid4(), password_fingerprint=password_fingerprint("$argon2id$stored")
    )

    for other in (TokenType.ACCESS, TokenType.REFRESH, TokenType.INVITE):
        with pytest.raises(InvalidToken):
            decode_token(token, other)
    with pytest.raises(InvalidToken):
        decode_token(
            issue_invite_token(uuid4(), password_fingerprint=password_fingerprint(None)),
            TokenType.PASSWORD_RESET,
        )


def test_password_reset_without_a_fingerprint_claim_is_rejected():
    """Should refuse a reset-typed token that carries no fingerprint, like an invite."""
    now = datetime.now(UTC)
    payload = {
        "sub": str(uuid4()),
        "typ": TokenType.PASSWORD_RESET.value,
        "iat": now,
        "exp": now + timedelta(minutes=5),
        "jti": "x",
    }
    token = jwt.encode(payload, SECRET, algorithm=ALGORITHM)

    with pytest.raises(InvalidToken):
        decode_token(token, TokenType.PASSWORD_RESET)


def test_password_reset_ttl_is_configurable(monkeypatch: pytest.MonkeyPatch):
    """Should honour JWT_PASSWORD_RESET_TTL_SECONDS."""
    monkeypatch.setenv("JWT_PASSWORD_RESET_TTL_SECONDS", "120")

    claims = decode_token(
        issue_password_reset_token(uuid4(), password_fingerprint=password_fingerprint(None)),
        TokenType.PASSWORD_RESET,
    )

    assert claims.expires_at - claims.issued_at == timedelta(seconds=120)


def test_refresh_tokens_carry_their_session_family():
    """Should sign the session id in and hand it back on decode."""
    principal_id = uuid4()
    session_id = uuid4()

    claims = decode_token(
        issue_refresh_token(principal_id, session_id=session_id, token_id="abc123"),
        TokenType.REFRESH,
    )

    assert claims.session_id == session_id
    assert claims.token_id == "abc123"


def test_a_refresh_token_without_a_session_is_refused():
    """Should refuse a pre-session-family refresh token: it cannot be checked for reuse."""
    issued_at = datetime.now(UTC)
    legacy = jwt.encode(
        {
            "sub": str(uuid4()),
            "typ": "refresh",
            "iat": issued_at,
            "exp": issued_at + timedelta(days=1),
            "jti": uuid4().hex,
        },
        tokens._secret(),
        algorithm=tokens.ALGORITHM,
    )

    with pytest.raises(InvalidToken, match="names no session"):
        decode_token(legacy, TokenType.REFRESH)


def test_access_tokens_carry_no_session():
    """Should keep access tokens stateless: no family, nothing to look up per request."""
    claims = decode_token(issue_access_token(uuid4()), TokenType.ACCESS)

    assert claims.session_id is None
