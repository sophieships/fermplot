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
    principal_id = uuid4()

    claims = decode_token(issue_access_token(principal_id), TokenType.ACCESS)

    assert claims.subject == principal_id
    assert claims.token_type is TokenType.ACCESS
    assert claims.token_id
    assert claims.expires_at > claims.issued_at


def test_refresh_token_round_trip():
    principal_id = uuid4()

    claims = decode_token(issue_refresh_token(principal_id, session_id=uuid4()), TokenType.REFRESH)

    assert claims.subject == principal_id
    assert claims.token_type is TokenType.REFRESH


def test_tokens_are_unique_per_issue():
    principal_id = uuid4()

    first = decode_token(issue_access_token(principal_id), TokenType.ACCESS)
    second = decode_token(issue_access_token(principal_id), TokenType.ACCESS)

    assert first.token_id != second.token_id


def test_default_ttls_apply():
    principal_id = uuid4()

    access = decode_token(issue_access_token(principal_id), TokenType.ACCESS)
    refresh = decode_token(issue_refresh_token(principal_id, session_id=uuid4()), TokenType.REFRESH)

    assert access.expires_at - access.issued_at == timedelta(minutes=15)
    assert refresh.expires_at - refresh.issued_at == timedelta(days=14)


def test_ttls_are_overridable_by_environment(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("JWT_ACCESS_TTL_SECONDS", "60")
    monkeypatch.setenv("JWT_REFRESH_TTL_SECONDS", "120")
    principal_id = uuid4()

    access = decode_token(issue_access_token(principal_id), TokenType.ACCESS)
    refresh = decode_token(issue_refresh_token(principal_id, session_id=uuid4()), TokenType.REFRESH)

    assert access.expires_at - access.issued_at == timedelta(seconds=60)
    assert refresh.expires_at - refresh.issued_at == timedelta(seconds=120)


@pytest.mark.parametrize("raw_ttl", ["0", "-1", "fifteen"])
def test_unusable_ttl_override_is_refused(monkeypatch: pytest.MonkeyPatch, raw_ttl: str):
    monkeypatch.setenv("JWT_ACCESS_TTL_SECONDS", raw_ttl)

    with pytest.raises(RuntimeError, match="JWT_ACCESS_TTL_SECONDS"):
        issue_access_token(uuid4())


def test_expired_token_is_rejected():
    expired = issue_access_token(uuid4(), ttl=timedelta(seconds=-1))

    with pytest.raises(InvalidToken):
        decode_token(expired, TokenType.ACCESS)


def test_access_token_is_rejected_where_a_refresh_is_expected():
    access = issue_access_token(uuid4())

    with pytest.raises(InvalidToken, match="refresh"):
        decode_token(access, TokenType.REFRESH)


def test_token_signed_with_another_secret_is_rejected(monkeypatch: pytest.MonkeyPatch):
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
    raw = issue_access_token(uuid4())
    header, payload, signature = raw.split(".")
    tampered = f"{header}.{payload[:-2]}xy.{signature}"

    with pytest.raises(InvalidToken):
        decode_token(tampered, TokenType.ACCESS)


def test_malformed_token_is_rejected():
    with pytest.raises(InvalidToken):
        decode_token("not-a-token", TokenType.ACCESS)


def test_token_missing_required_claims_is_rejected():
    thin = jwt.encode({"sub": str(uuid4()), "typ": "access"}, SECRET, algorithm=ALGORITHM)

    with pytest.raises(InvalidToken):
        decode_token(thin, TokenType.ACCESS)


def test_token_with_a_non_uuid_subject_is_rejected():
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
    monkeypatch.delenv("JWT_SECRET", raising=False)

    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        issue_access_token(uuid4())


def test_short_secret_is_refused(monkeypatch: pytest.MonkeyPatch):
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
    """A subprocess, not a reload: a reload rebinds InvalidToken and breaks every 401 path."""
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
    token = issue_invite_token(uuid4(), password_fingerprint=password_fingerprint(None))

    with pytest.raises(InvalidToken):
        decode_token(token, TokenType.ACCESS)
    with pytest.raises(InvalidToken):
        decode_token(token, TokenType.REFRESH)


def test_session_token_is_not_an_invite():
    with pytest.raises(InvalidToken):
        decode_token(issue_access_token(uuid4()), TokenType.INVITE)


def test_invite_without_a_fingerprint_claim_is_rejected():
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
    assert password_fingerprint(None) == password_fingerprint("")
    assert password_fingerprint(None) != password_fingerprint("$argon2id$stored")
    assert len(password_fingerprint("$argon2id$stored")) == 16


def test_invite_ttl_is_configurable(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("JWT_INVITE_TTL_SECONDS", "60")

    claims = decode_token(
        issue_invite_token(uuid4(), password_fingerprint=password_fingerprint(None)),
        TokenType.INVITE,
    )

    assert claims.expires_at - claims.issued_at == timedelta(seconds=60)


def test_password_reset_token_round_trip_carries_the_password_fingerprint():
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
    monkeypatch.setenv("JWT_PASSWORD_RESET_TTL_SECONDS", "120")

    claims = decode_token(
        issue_password_reset_token(uuid4(), password_fingerprint=password_fingerprint(None)),
        TokenType.PASSWORD_RESET,
    )

    assert claims.expires_at - claims.issued_at == timedelta(seconds=120)


def test_refresh_tokens_carry_their_session_family():
    principal_id = uuid4()
    session_id = uuid4()

    claims = decode_token(
        issue_refresh_token(principal_id, session_id=session_id, token_id="abc123"),
        TokenType.REFRESH,
    )

    assert claims.session_id == session_id
    assert claims.token_id == "abc123"


def test_a_refresh_token_without_a_session_is_refused():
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


def test_legacy_access_tokens_remain_readable_without_a_session():
    claims = decode_token(issue_access_token(uuid4()), TokenType.ACCESS)

    assert claims.session_id is None


def test_access_tokens_identify_the_authenticated_session():
    session_id = uuid4()
    claims = decode_token(issue_access_token(uuid4(), session_id=session_id), TokenType.ACCESS)

    assert claims.session_id == session_id


@pytest.mark.parametrize("session_id", [None, "", "invalid", 42, []])
def test_access_tokens_reject_malformed_session_claims(session_id):
    payload = jwt.decode(issue_access_token(uuid4()), SECRET, algorithms=[ALGORITHM])
    payload["sid"] = session_id
    token = jwt.encode(payload, SECRET, algorithm=ALGORITHM)

    with pytest.raises(InvalidToken, match="names no session"):
        decode_token(token, TokenType.ACCESS)
