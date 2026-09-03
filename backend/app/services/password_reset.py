"""Self-service password reset tokens, bound to the account's current password for an hour.

These helpers write nothing; the endpoint owns the transaction and error mapping.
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
    """One encoded reset JWT and when it stops being accepted."""

    token: str
    expires_at: datetime


def issue_password_reset(user: User) -> IssuedReset:
    """Mint a reset link for an account, bound to its current credential (unset ones included)."""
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
            changed. Callers must not distinguish these to the client.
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
