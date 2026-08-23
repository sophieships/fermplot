"""Signed session tokens for JWT authentication mode.

The secret is read from the environment on every use, mirroring
``get_auth_mode()``. Importing this module while ``AUTH_MODE=jwt`` without a
usable configuration refuses loudly: the alternative is a process that boots
healthy and fails every authenticated request with a 500.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import Enum
from uuid import UUID, uuid4

import jwt

ALGORITHM = "HS256"
DEFAULT_ACCESS_TTL = timedelta(minutes=15)
DEFAULT_REFRESH_TTL = timedelta(days=14)
ACCESS_TTL_ENV = "JWT_ACCESS_TTL_SECONDS"
REFRESH_TTL_ENV = "JWT_REFRESH_TTL_SECONDS"
SECRET_ENV = "JWT_SECRET"
# RFC 7518 §3.2: an HMAC-SHA256 key must be at least as long as the digest.
MIN_SECRET_LENGTH = 32
_REQUIRED_CLAIMS = ["sub", "typ", "iat", "exp", "jti"]


class TokenType(str, Enum):
    """Session token flavours distinguished by the ``typ`` claim."""

    ACCESS = "access"
    REFRESH = "refresh"


class InvalidToken(Exception):
    """Raised for every rejection of a token: expired, tampered, malformed, wrong type.

    A misconfigured signing secret is not one of these — that raises
    ``RuntimeError``, so a configuration fault cannot be mistaken for a bad
    token by a caller that only handles this exception.
    """


@dataclass(frozen=True)
class TokenClaims:
    """Validated claims carried by a session token.

    Attributes:
        subject: The principal the token was issued for.
        token_type: The flavour the caller required when decoding.
        issued_at: When the token was signed.
        expires_at: When the token stops being accepted.
        token_id: The ``jti`` claim — unique per issued token.
    """

    subject: UUID
    token_type: TokenType
    issued_at: datetime
    expires_at: datetime
    token_id: str


def _secret() -> str:
    """Return the signing secret.

    Raises:
        RuntimeError: If ``JWT_SECRET`` is unset, empty, or too short to sign with.
    """
    secret = os.getenv(SECRET_ENV, "")
    if not secret:
        raise RuntimeError(
            f"{SECRET_ENV} must be set to a random value when AUTH_MODE=jwt"
        )
    if len(secret) < MIN_SECRET_LENGTH:
        raise RuntimeError(
            f"{SECRET_ENV} must be at least {MIN_SECRET_LENGTH} characters"
        )
    return secret


def _ttl(variable_name: str, default: timedelta) -> timedelta:
    """Return a TTL from the environment, falling back to the default.

    Raises:
        RuntimeError: If the variable is set to something other than a positive
            whole number of seconds.
    """
    raw_value = os.getenv(variable_name)
    if raw_value in (None, ""):
        return default
    try:
        seconds = int(raw_value)
    except ValueError:
        raise RuntimeError(f"{variable_name} must be a whole number of seconds") from None
    if seconds <= 0:
        raise RuntimeError(f"{variable_name} must be a positive number of seconds")
    return timedelta(seconds=seconds)


def access_ttl() -> timedelta:
    """Return the configured access-token lifetime.

    Returns:
        ``JWT_ACCESS_TTL_SECONDS`` or the 15-minute default. The sign-in
        endpoint needs this to give the access cookie the same lifetime as the
        token inside it.
    """
    return _ttl(ACCESS_TTL_ENV, DEFAULT_ACCESS_TTL)


def refresh_ttl() -> timedelta:
    """Return the configured refresh-token lifetime.

    Returns:
        ``JWT_REFRESH_TTL_SECONDS`` or the 14-day default.
    """
    return _ttl(REFRESH_TTL_ENV, DEFAULT_REFRESH_TTL)


def _issue(principal_id: UUID, token_type: TokenType, ttl: timedelta) -> str:
    """Sign one token for a principal."""
    issued_at = datetime.now(UTC)
    payload = {
        "sub": str(principal_id),
        "typ": token_type.value,
        "iat": issued_at,
        "exp": issued_at + ttl,
        "jti": uuid4().hex,
    }
    return jwt.encode(payload, _secret(), algorithm=ALGORITHM)


def issue_access_token(principal_id: UUID, *, ttl: timedelta | None = None) -> str:
    """Issue a short-lived access token for a principal.

    Args:
        principal_id: The principal the token authenticates.
        ttl: Lifetime override; defaults to ``JWT_ACCESS_TTL_SECONDS`` or 15 minutes.

    Returns:
        The encoded JWT.
    """
    return _issue(
        principal_id,
        TokenType.ACCESS,
        ttl if ttl is not None else access_ttl(),
    )


def issue_refresh_token(principal_id: UUID, *, ttl: timedelta | None = None) -> str:
    """Issue a long-lived refresh token for a principal.

    Args:
        principal_id: The principal the token authenticates.
        ttl: Lifetime override; defaults to ``JWT_REFRESH_TTL_SECONDS`` or 14 days.

    Returns:
        The encoded JWT.
    """
    return _issue(
        principal_id,
        TokenType.REFRESH,
        ttl if ttl is not None else refresh_ttl(),
    )


def decode_token(raw: str, expected_type: TokenType) -> TokenClaims:
    """Verify a token and return its claims.

    Args:
        raw: The encoded JWT.
        expected_type: The token flavour the caller requires.

    Returns:
        The validated claims.

    Raises:
        InvalidToken: For every rejection of the token — bad signature, expired,
            malformed, missing claims, unparseable subject, or the wrong
            ``typ``. Callers must not distinguish these; the client learns only
            that the token failed.
        RuntimeError: If the signing secret is missing or unusable. This is a
            configuration fault, not a rejection, and must not become a 401.
    """
    # Read the secret outside the guard: a configuration error must never be
    # caught and reported to a client as a bad token.
    secret = _secret()
    try:
        payload = jwt.decode(
            raw,
            secret,
            algorithms=[ALGORITHM],
            options={"require": _REQUIRED_CLAIMS},
        )
    except jwt.PyJWTError as exc:
        raise InvalidToken(str(exc)) from exc

    if payload["typ"] != expected_type.value:
        raise InvalidToken(f"Expected a {expected_type.value} token")
    try:
        subject = UUID(payload["sub"])
    except (AttributeError, TypeError, ValueError) as exc:
        raise InvalidToken("Token subject is not a principal ID") from exc

    return TokenClaims(
        subject=subject,
        token_type=expected_type,
        issued_at=datetime.fromtimestamp(payload["iat"], UTC),
        expires_at=datetime.fromtimestamp(payload["exp"], UTC),
        token_id=payload["jti"],
    )


# A JWT deployment whose token configuration cannot work must fail at start-up,
# not on the first sign-in — otherwise the process boots healthy and 500s on the
# first authenticated request. AuthMode lives in app.core.auth, which imports
# this module, so the mode is compared as a literal here.
if os.getenv("AUTH_MODE") == "jwt":
    _secret()
    access_ttl()
    refresh_ttl()
