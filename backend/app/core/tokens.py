"""Signed session tokens for JWT authentication mode.

The secret is read from the environment on every use. Importing this module with
``AUTH_MODE=jwt`` and no usable secret raises at import, so the process cannot boot
healthy and 500 on every authenticated request.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import Enum
from uuid import UUID, uuid4

import jwt

from app.core.auth_config import AuthMode
from app.core.clock import utc_now
from app.core.env import env_int

ALGORITHM = "HS256"
DEFAULT_ACCESS_TTL = timedelta(minutes=15)
DEFAULT_REFRESH_TTL = timedelta(days=14)
DEFAULT_SESSION_TTL = timedelta(days=30)
DEFAULT_INVITE_TTL = timedelta(days=7)
DEFAULT_PASSWORD_RESET_TTL = timedelta(hours=1)
ACCESS_TTL_ENV = "JWT_ACCESS_TTL_SECONDS"
REFRESH_TTL_ENV = "JWT_REFRESH_TTL_SECONDS"
SESSION_TTL_ENV = "JWT_SESSION_TTL_SECONDS"
INVITE_TTL_ENV = "JWT_INVITE_TTL_SECONDS"
PASSWORD_RESET_TTL_ENV = "JWT_PASSWORD_RESET_TTL_SECONDS"
PASSWORD_FINGERPRINT_CLAIM = "pwf"
LINK_GENERATION_CLAIM = "lgn"
SESSION_CLAIM = "sid"
SECRET_ENV = "JWT_SECRET"
# RFC 7518 §3.2: an HMAC-SHA256 key must be at least as long as the digest.
MIN_SECRET_LENGTH = 32
_REQUIRED_CLAIMS = ["sub", "typ", "iat", "exp", "jti"]


class TokenType(str, Enum):
    """Session token flavours distinguished by the ``typ`` claim."""

    ACCESS = "access"
    REFRESH = "refresh"
    INVITE = "invite"
    PASSWORD_RESET = "password_reset"


# Token types bound to the account's credential and link generation: they die when the
# password changes or a later link is issued.
_CREDENTIAL_BOUND_TYPES = frozenset({TokenType.INVITE, TokenType.PASSWORD_RESET})


class InvalidToken(Exception):
    """Raised for every rejection of a token: expired, tampered, malformed, wrong type.

    A misconfigured signing secret raises ``RuntimeError`` instead, so a configuration
    fault cannot be handled as a bad token.
    """


@dataclass(frozen=True)
class TokenClaims:
    """Validated claims carried by a session token.

    Attributes:
        password_fingerprint: For invite and password-reset tokens, the fingerprint of
            the account's hash when the link was issued; ``None`` otherwise.
        link_generation: For invite tokens the account's link generation, and for
            password-reset tokens its reset generation, when the link was issued;
            ``None`` otherwise.
        session_id: For refresh tokens, the ``user_sessions`` row; ``None`` otherwise.
    """

    subject: UUID
    token_type: TokenType
    issued_at: datetime
    expires_at: datetime
    token_id: str
    password_fingerprint: str | None = None
    link_generation: int | None = None
    session_id: UUID | None = None

    @property
    def expired(self) -> bool:
        """Return whether the token has expired since it was decoded."""
        return self.expires_at <= utc_now()


def _secret() -> str:
    """Return the signing secret.

    Raises:
        RuntimeError: If ``JWT_SECRET`` is unset, empty, or too short to sign with.
    """
    secret = os.getenv(SECRET_ENV, "")
    if not secret:
        raise RuntimeError(f"{SECRET_ENV} must be set to a random value when AUTH_MODE=jwt")
    if len(secret) < MIN_SECRET_LENGTH:
        raise RuntimeError(f"{SECRET_ENV} must be at least {MIN_SECRET_LENGTH} characters")
    return secret


def access_ttl() -> timedelta:
    """Return ``JWT_ACCESS_TTL_SECONDS`` or the 15-minute default."""
    return timedelta(
        seconds=env_int(
            ACCESS_TTL_ENV,
            default=int(DEFAULT_ACCESS_TTL.total_seconds()),
            minimum=0,
            blank="default",
            invalid="must be a whole number of seconds",
            below_minimum="must be a positive number of seconds",
        )
    )


def refresh_ttl() -> timedelta:
    """Return ``JWT_REFRESH_TTL_SECONDS`` or the 14-day default."""
    return timedelta(
        seconds=env_int(
            REFRESH_TTL_ENV,
            default=int(DEFAULT_REFRESH_TTL.total_seconds()),
            minimum=0,
            blank="default",
            invalid="must be a whole number of seconds",
            below_minimum="must be a positive number of seconds",
        )
    )


def session_ttl() -> timedelta:
    """Return ``JWT_SESSION_TTL_SECONDS`` or the 30-day default."""
    return timedelta(
        seconds=env_int(
            SESSION_TTL_ENV,
            default=int(DEFAULT_SESSION_TTL.total_seconds()),
            minimum=0,
            blank="default",
            invalid="must be a whole number of seconds",
            below_minimum="must be a positive number of seconds",
        )
    )


def invite_ttl() -> timedelta:
    """Return ``JWT_INVITE_TTL_SECONDS`` or the 7-day default."""
    return timedelta(
        seconds=env_int(
            INVITE_TTL_ENV,
            default=int(DEFAULT_INVITE_TTL.total_seconds()),
            minimum=0,
            blank="default",
            invalid="must be a whole number of seconds",
            below_minimum="must be a positive number of seconds",
        )
    )


def password_reset_ttl() -> timedelta:
    """Return ``JWT_PASSWORD_RESET_TTL_SECONDS`` or the 1-hour default."""
    return timedelta(
        seconds=env_int(
            PASSWORD_RESET_TTL_ENV,
            default=int(DEFAULT_PASSWORD_RESET_TTL.total_seconds()),
            minimum=0,
            blank="default",
            invalid="must be a whole number of seconds",
            below_minimum="must be a positive number of seconds",
        )
    )


def _issue(
    principal_id: UUID,
    token_type: TokenType,
    ttl: timedelta,
    extra_claims: dict[str, str | int] | None = None,
    token_id: str | None = None,
    issued_at: datetime | None = None,
) -> str:
    """Sign one token for a principal."""
    issued_at = issued_at or utc_now()
    payload = {
        "sub": str(principal_id),
        "typ": token_type.value,
        "iat": issued_at,
        "exp": issued_at + ttl,
        "jti": token_id or uuid4().hex,
        **(extra_claims or {}),
    }
    return jwt.encode(payload, _secret(), algorithm=ALGORITHM)


def issue_access_token(
    principal_id: UUID, *, session_id: UUID | None = None, ttl: timedelta | None = None
) -> str:
    """Issue a short-lived access token for a principal."""
    return _issue(
        principal_id,
        TokenType.ACCESS,
        ttl if ttl is not None else access_ttl(),
        extra_claims={SESSION_CLAIM: str(session_id)} if session_id is not None else None,
    )


def issue_refresh_token(
    principal_id: UUID,
    *,
    session_id: UUID,
    token_id: str | None = None,
    ttl: timedelta | None = None,
) -> str:
    """Issue a long-lived refresh token for a principal, bound to a session family.

    ``session_id`` is required: ``decode_token`` refuses a refresh token with no family.
    ``token_id`` is the ``jti`` the caller already recorded as the family's current one.
    """
    return _issue(
        principal_id,
        TokenType.REFRESH,
        ttl if ttl is not None else refresh_ttl(),
        {SESSION_CLAIM: str(session_id)},
        token_id=token_id,
    )


def issue_invite_token(
    principal_id: UUID,
    *,
    password_fingerprint: str,
    link_generation: int,
    ttl: timedelta | None = None,
    issued_at: datetime | None = None,
    token_id: str | None = None,
) -> str:
    """Issue a token that lets its holder set the account's password once.

    ``password_fingerprint`` and ``link_generation`` are bound in so the token dies when
    the password changes or the account's link generation moves on. The same
    ``issued_at``, ``ttl`` and ``token_id`` sign the same token again.
    """
    return _issue(
        principal_id,
        TokenType.INVITE,
        ttl if ttl is not None else invite_ttl(),
        {PASSWORD_FINGERPRINT_CLAIM: password_fingerprint, LINK_GENERATION_CLAIM: link_generation},
        token_id=token_id,
        issued_at=issued_at,
    )


def issue_password_reset_token(
    principal_id: UUID,
    *,
    password_fingerprint: str,
    link_generation: int,
    ttl: timedelta | None = None,
) -> str:
    """Issue a token that lets its holder replace the account's password once.

    ``password_fingerprint`` and ``link_generation``, the account's reset generation, are
    bound in so the token dies when the password changes or that generation moves on,
    including when this token is the one used.
    """
    return _issue(
        principal_id,
        TokenType.PASSWORD_RESET,
        ttl if ttl is not None else password_reset_ttl(),
        {PASSWORD_FINGERPRINT_CLAIM: password_fingerprint, LINK_GENERATION_CLAIM: link_generation},
    )


def decode_token(raw: str, expected_type: TokenType) -> TokenClaims:
    """Verify a token and return its claims.

    Raises:
        InvalidToken: For every rejection: bad signature, expired, malformed, missing
            claims, unparseable subject, or the wrong ``typ``.
        RuntimeError: If the signing secret is missing or unusable; a configuration
            fault that must not become a 401.
    """
    # The secret is read outside the guard so a configuration error is never reported to
    # a client as a bad token.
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

    fingerprint: str | None = None
    generation: int | None = None
    if expected_type in _CREDENTIAL_BOUND_TYPES:
        fingerprint = payload.get(PASSWORD_FINGERPRINT_CLAIM)
        if not isinstance(fingerprint, str) or not fingerprint:
            raise InvalidToken(f"{expected_type.value} token carries no password fingerprint")
        generation = payload.get(LINK_GENERATION_CLAIM)
        # Exact type: a JSON true would pass isinstance as generation 1.
        if type(generation) is not int:
            raise InvalidToken(f"{expected_type.value} token carries no link generation")

    session_id: UUID | None = None
    if expected_type is TokenType.REFRESH or (
        expected_type is TokenType.ACCESS and SESSION_CLAIM in payload
    ):
        try:
            session_id = UUID(payload[SESSION_CLAIM])
        except (KeyError, AttributeError, TypeError, ValueError) as exc:
            raise InvalidToken(f"{expected_type.value.title()} token names no session") from exc

    return TokenClaims(
        subject=subject,
        token_type=expected_type,
        issued_at=datetime.fromtimestamp(payload["iat"], UTC),
        expires_at=datetime.fromtimestamp(payload["exp"], UTC),
        token_id=payload["jti"],
        password_fingerprint=fingerprint,
        link_generation=generation,
        session_id=session_id,
    )


# Fail at start-up, not on the first sign-in, when the token configuration cannot work.
if os.getenv("AUTH_MODE") == AuthMode.JWT:
    _secret()
    access_ttl()
    refresh_ttl()
    invite_ttl()
    password_reset_ttl()
