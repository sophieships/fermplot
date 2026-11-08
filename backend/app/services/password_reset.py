"""Self-service password reset tokens, bound to the account's current password for an hour.

These helpers flush; the endpoint owns the transaction and error mapping.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session

from app.core.clock import utc_now
from app.core.digests import short_fingerprint
from app.core.tokens import (
    InvalidToken,
    TokenClaims,
    TokenType,
    decode_token,
    issue_password_reset_token,
    password_reset_ttl,
)
from app.models.domain import User
from app.services.users import link_is_current, lock_user, retire_resets


class InvalidPasswordResetError(Exception):
    """Raised for every reset link the account can no longer honour: expired, used, unknown."""


@dataclass(frozen=True)
class IssuedReset:
    """One encoded reset JWT and when it stops being accepted."""

    token: str
    expires_at: datetime


def issue_password_reset(user: User) -> IssuedReset:
    """Mint a reset link bound to the account's reset generation and credential, set or not."""
    ttl = password_reset_ttl()
    token = issue_password_reset_token(
        user.id,
        password_fingerprint=short_fingerprint((user.password_hash or "").encode()),
        link_generation=user.reset_generation,
        ttl=ttl,
    )
    return IssuedReset(token=token, expires_at=utc_now() + ttl)


def reissue_password_reset(db: Session, user: User) -> IssuedReset | None:
    """Retire the account's earlier reset links and mint a fresh one; ``None`` once it is inactive.

    Its invites stay live: anyone may ask for a reset, and the account's own email gets it.
    """
    if not retire_resets(db, user):
        return None
    return issue_password_reset(user)


def _decode_password_reset(token: str) -> TokenClaims:
    try:
        return decode_token(token, TokenType.PASSWORD_RESET)
    except InvalidToken as exc:
        raise InvalidPasswordResetError(str(exc)) from exc


def _validate_password_reset(user: User | None, claims: TokenClaims) -> User:
    if user is None or not user.is_active:
        raise InvalidPasswordResetError("Reset names no active account")
    if claims.expired:
        raise InvalidPasswordResetError("Reset expired while it waited for the account")
    if not link_is_current(user, claims):
        raise InvalidPasswordResetError("Reset was already used or superseded")
    return user


def resolve_password_reset(db: Session, token: str) -> User:
    """Preview the active account whose current credential still matches the link.

    Raises:
        InvalidPasswordResetError: If the link is invalid, expired, superseded, or used.
    """
    claims = _decode_password_reset(token)
    user = db.query(User).filter(User.id == claims.subject).first()
    return _validate_password_reset(user, claims)


def redeem_password_reset(db: Session, token: str) -> User:
    """Lock and validate the account before replacing its credential in this transaction.

    The caller holds the lock through password replacement and session creation to commit.

    Raises:
        InvalidPasswordResetError: If the link is invalid, expired, superseded, or used.
    """
    claims = _decode_password_reset(token)
    user = lock_user(db, claims.subject)
    return _validate_password_reset(user, claims)
