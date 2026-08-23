"""Self-service password reset: the link a person asks for, and what it may do.

The shape is the invite's, deliberately: a signed token bound to the account's
current password fingerprint, so it is single-use without a token store and
dies the moment the password changes. What differs is the lifetime (an hour,
not a week) and the purpose — an invite sets a first password, a reset replaces
one that already guards data. These helpers write nothing; the endpoint owns
the transaction boundary and the HTTP mapping of the error raised here.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.core.tokens import (
    InvalidToken,
    TokenType,
    decode_token,
    issue_password_reset_token,
    password_fingerprint,
    password_reset_ttl,
)
from app.models.domain import User


class InvalidPasswordResetError(Exception):
    """Raised for every reset link the account can no longer honour: expired, used, unknown."""


@dataclass(frozen=True)
class IssuedReset:
    """One password-reset token and when it stops being accepted.

    Attributes:
        token: The encoded reset JWT.
        expires_at: When the token stops being accepted.
    """

    token: str
    expires_at: datetime


def issue_password_reset(user: User) -> IssuedReset:
    """Mint a reset link for an account, bound to its current credential.

    Works for an account that has no password yet as well: the fingerprint of
    an unset credential is what a first invite binds to, so a person who lost
    their invite mail can recover through the same door.
    """
    ttl = password_reset_ttl()
    token = issue_password_reset_token(
        user.id,
        password_fingerprint=password_fingerprint(user.password_hash),
        ttl=ttl,
    )
    return IssuedReset(token=token, expires_at=datetime.now(UTC) + ttl)


def resolve_password_reset(db: Session, token: str) -> User:
    """Return the account a reset token can still set a password for.

    Raises:
        InvalidPasswordResetError: If the token is not a valid reset, names no
            active account, or was issued against a credential that has since
            changed — which is what "already used" looks like without a token
            store. Callers must not distinguish these to the client.
    """
    try:
        claims = decode_token(token, TokenType.PASSWORD_RESET)
    except InvalidToken as exc:
        raise InvalidPasswordResetError(str(exc)) from exc
    user = db.query(User).filter(User.id == claims.subject).first()
    if user is None or not user.is_active:
        raise InvalidPasswordResetError("Reset names no active account")
    if claims.password_fingerprint != password_fingerprint(user.password_hash):
        raise InvalidPasswordResetError("Reset was already used or superseded")
    return user
