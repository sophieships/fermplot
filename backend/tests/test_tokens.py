"""Signed-token claims, separation of credential types, and malformed input."""

import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import jwt
import pytest

from app.core.tokens import (
    ALGORITHM,
    InvalidToken,
    TokenType,
    decode_token,
    issue_access_token,
    issue_invite_token,
    issue_password_reset_token,
    issue_refresh_token,
)

SECRET = "test-signing-secret-of-sufficient-length"
ISSUERS = {
    TokenType.ACCESS: issue_access_token,
    TokenType.REFRESH: issue_refresh_token,
    TokenType.INVITE: issue_invite_token,
    TokenType.PASSWORD_RESET: issue_password_reset_token,
}


@pytest.fixture(autouse=True)
def jwt_secret(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", SECRET)
    for kind in TokenType:
        monkeypatch.delenv(f"JWT_{kind.value.upper()}_TTL_SECONDS", raising=False)


@pytest.mark.parametrize(
    "kind,default_seconds",
    [
        (TokenType.ACCESS, 900),
        (TokenType.REFRESH, 1209600),
        (TokenType.INVITE, 604800),
        (TokenType.PASSWORD_RESET, 3600),
    ],
)
def test_tokens_preserve_claims_ttl_and_type_boundary(monkeypatch, kind, default_seconds):
    principal_id, session_id = uuid4(), uuid4()
    fingerprint = "5f1c0e3a9b7d2c48"
    extra = (
        {"session_id": session_id}
        if kind is TokenType.REFRESH
        else {"password_fingerprint": fingerprint, "link_generation": 3}
        if kind in (TokenType.INVITE, TokenType.PASSWORD_RESET)
        else {}
    )
    issue = ISSUERS[kind]
    raw = issue(principal_id, **extra)
    claims = decode_token(raw, kind)
    assert claims.subject == principal_id
    assert claims.token_type is kind
    assert claims.token_id
    assert claims.expires_at - claims.issued_at == timedelta(seconds=default_seconds)
    assert claims.session_id == (session_id if kind is TokenType.REFRESH else None)
    assert claims.password_fingerprint == extra.get("password_fingerprint")
    assert claims.link_generation == extra.get("link_generation")
    assert decode_token(issue(principal_id, **extra), kind).token_id != claims.token_id
    for other in TokenType:
        if other is not kind:
            with pytest.raises(InvalidToken):
                decode_token(raw, other)
    monkeypatch.setenv(f"JWT_{kind.value.upper()}_TTL_SECONDS", "60")
    overridden = decode_token(issue(principal_id, **extra), kind)
    assert overridden.expires_at - overridden.issued_at == timedelta(seconds=60)
    with pytest.raises(InvalidToken):
        decode_token(issue(principal_id, ttl=timedelta(seconds=-1), **extra), kind)


@pytest.mark.parametrize("raw_ttl", ["0", "-1", "fifteen"])
def test_unusable_ttl_override_is_refused(monkeypatch, raw_ttl):
    monkeypatch.setenv("JWT_ACCESS_TTL_SECONDS", raw_ttl)
    with pytest.raises(RuntimeError, match="JWT_ACCESS_TTL_SECONDS"):
        issue_access_token(uuid4())


@pytest.mark.parametrize("damage", ["secret", "signature", "syntax", "claims", "subject"])
def test_invalid_access_tokens_are_rejected(damage):
    raw = issue_access_token(uuid4())
    payload = jwt.decode(raw, SECRET, algorithms=[ALGORITHM])
    if damage == "secret":
        raw = jwt.encode(payload, "a-different-secret-of-sufficient-length", algorithm=ALGORITHM)
    elif damage == "signature":
        header, encoded, signature = raw.split(".")
        raw = f"{header}.{encoded[:-2]}xy.{signature}"
    elif damage == "syntax":
        raw = "not-a-token"
    else:
        payload = (
            {"sub": str(uuid4()), "typ": "access"}
            if damage == "claims"
            else {**payload, "sub": "not-a-uuid"}
        )
        raw = jwt.encode(payload, SECRET, algorithm=ALGORITHM)
    with pytest.raises(InvalidToken):
        decode_token(raw, TokenType.ACCESS)


@pytest.mark.parametrize("secret", [None, "a" * 31])
def test_unusable_secret_is_refused(monkeypatch, secret):
    if secret is None:
        monkeypatch.delenv("JWT_SECRET")
    else:
        monkeypatch.setenv("JWT_SECRET", secret)
    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        issue_access_token(uuid4())


@pytest.mark.parametrize(
    "environment,expected",
    [
        ({"JWT_SECRET": ""}, "JWT_SECRET"),
        ({"JWT_SECRET": SECRET, "JWT_ACCESS_TTL_SECONDS": "15m"}, "JWT_ACCESS_TTL_SECONDS"),
    ],
)
def test_importing_in_jwt_mode_refuses_an_unusable_configuration(environment, expected):
    completed = subprocess.run(
        [sys.executable, "-c", "import app.core.tokens"],
        cwd=Path(__file__).resolve().parents[1],
        env={
            **{k: v for k, v in os.environ.items() if not k.startswith("JWT_")},
            "AUTH_MODE": "jwt",
            **environment,
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode != 0
    assert expected in completed.stderr


@pytest.mark.parametrize(
    "bound", [{}, {"pwf": "5f1c0e3a9b7d2c48"}, {"pwf": "5f1c0e3a9b7d2c48", "lgn": True}]
)
@pytest.mark.parametrize("kind", [TokenType.INVITE, TokenType.PASSWORD_RESET])
def test_credential_bound_token_without_a_fingerprint_or_generation_is_rejected(kind, bound):
    payload = {
        "sub": str(uuid4()),
        "typ": kind.value,
        "iat": datetime.now(UTC),
        "exp": datetime.now(UTC) + timedelta(hours=1),
        "jti": "missing-binding",
        **bound,
    }
    with pytest.raises(InvalidToken):
        decode_token(jwt.encode(payload, SECRET, algorithm=ALGORITHM), kind)


def test_session_tokens_identify_the_authenticated_family():
    principal_id, session_id = uuid4(), uuid4()
    refresh = decode_token(
        issue_refresh_token(principal_id, session_id=session_id, token_id="abc123"),
        TokenType.REFRESH,
    )
    assert refresh.session_id == session_id
    assert refresh.token_id == "abc123"
    access = decode_token(issue_access_token(principal_id, session_id=session_id), TokenType.ACCESS)
    assert access.session_id == session_id
    assert decode_token(issue_access_token(principal_id), TokenType.ACCESS).session_id is None


@pytest.mark.parametrize("session_id", [None, "", "invalid", 42, []])
@pytest.mark.parametrize("kind", [TokenType.ACCESS, TokenType.REFRESH])
def test_session_tokens_reject_malformed_session_claims(session_id, kind):
    payload = jwt.decode(issue_access_token(uuid4()), SECRET, algorithms=[ALGORITHM])
    payload.update(typ=kind.value, sid=session_id)
    with pytest.raises(InvalidToken, match="names no session"):
        decode_token(jwt.encode(payload, SECRET, algorithm=ALGORITHM), kind)


def test_a_refresh_token_without_a_session_is_refused():
    payload = jwt.decode(issue_access_token(uuid4()), SECRET, algorithms=[ALGORITHM])
    payload["typ"] = "refresh"
    with pytest.raises(InvalidToken, match="names no session"):
        decode_token(jwt.encode(payload, SECRET, algorithm=ALGORITHM), TokenType.REFRESH)
