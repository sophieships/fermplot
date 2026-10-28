"""Persisted refresh-token families: start, rotate, detect reuse, revoke (#510).

Each family has one current refresh ``jti``. Presenting the just-retired ``jti``
within ``ROTATION_GRACE`` (two tabs racing) returns the current token; any other
retired ``jti`` is a leak and revokes the whole family. Helpers flush but never
commit; callers hold row locks until committing the rotation or revocation.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import and_, delete, or_, select
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.core.clock import utc_now
from app.core.demo_access import (
    DemoAccountUnsafeError,
    demo_session_lifetime,
    demo_user_email,
)
from app.core.rate_limit import _get_client_ip
from app.core.tokens import (
    InvalidToken,
    TokenClaims,
    TokenType,
    access_ttl,
    decode_token,
    issue_refresh_token,
    refresh_ttl,
)
from app.models.domain import User, UserSession

logger = logging.getLogger(__name__)

# Long enough for two tabs racing the same refresh; short enough that a replayed copy is useless.
ROTATION_GRACE = timedelta(seconds=60)

MAX_USER_AGENT_LENGTH = 255
MAX_IP_LENGTH = 45

REASON_LOGOUT = "logout"
REASON_REUSE = "reuse_detected"
REASON_PASSWORD_CHANGED = "password_changed"
REASON_DEACTIVATED = "deactivated"
REASON_LIFETIME_EXCEEDED = "lifetime_exceeded"
REASON_DEMO_UNSAFE = "demo_unsafe"


class SessionError(Exception):
    """Base for every reason a refresh token is not honoured by its family."""


class SessionUnknownError(SessionError):
    """The token names a session that does not exist (or belongs to another account)."""


class SessionRevokedError(SessionError):
    """The family was revoked earlier — by logout, a password change, or a detected reuse."""


class SessionExpiredError(SessionError):
    """The refresh token expired while its family's row lock was awaited."""


class SessionLifetimeExceededError(SessionError):
    """The family is older than the account's session cap; presenting it revoked it."""


class SessionReuseError(SessionError):
    """The token was rotated away already; presenting it revoked the family just now."""


def _truncate(value: str | None, limit: int) -> str | None:
    if value is None:
        return None
    return value[:limit]


def start_session(db: Session, user: User, *, request: Request | None) -> tuple[UserSession, str]:
    """Open a new session family for a sign-in; return the flushed row and first refresh token."""
    session = UserSession(
        id=uuid4(),
        user_id=user.id,
        created_at=utc_now(),
        last_rotated_at=utc_now(),
        user_agent=_truncate(
            request.headers.get("user-agent") if request is not None else None,
            MAX_USER_AGENT_LENGTH,
        ),
        ip_address=_truncate(
            _get_client_ip(request) if request is not None else None, MAX_IP_LENGTH
        ),
    )
    token = _mint_for(session)
    db.add(session)
    db.flush()
    return session, token


def _mint_for(session: UserSession) -> str:
    """Write the family's new current jti to the row, then mint the matching refresh token."""
    session.previous_token_id = session.current_token_id
    session.current_token_id = uuid4().hex
    return _sign_current(session)


def _sign_current(session: UserSession) -> str:
    """Sign a refresh token carrying the family's current ``jti``."""
    return issue_refresh_token(
        session.user_id, session_id=session.id, token_id=session.current_token_id
    )


def _load_session(db: Session, session_id: UUID) -> UserSession | None:
    return (
        db.query(UserSession)
        .filter(UserSession.id == session_id)
        .populate_existing()
        .with_for_update()
        .first()
    )


def rotate_session(
    db: Session, claims: TokenClaims, *, max_age: timedelta | None = None
) -> str:
    """Exchange a presented refresh token for the family's next one.

    ``max_age`` caps how long after it started the family may still be refreshed.

    Returns:
        The next encoded refresh token, or the current one without rotating
        when the presented token was retired within ``ROTATION_GRACE``.

    Raises:
        SessionUnknownError: If no row matches ``claims.session_id`` and subject.
        SessionExpiredError: If the token expired before the family's row was locked.
        SessionRevokedError: If the family was already revoked.
        SessionLifetimeExceededError: If the family is older than ``max_age``; the
            family is revoked before this is raised.
        SessionReuseError: If the ``jti`` is neither current nor inside the
            grace; the family is revoked before this is raised.
    """
    session = _load_session(db, claims.session_id) if claims.session_id else None
    if session is None or session.user_id != claims.subject:
        raise SessionUnknownError(f"Refresh token names unknown session {claims.session_id}")
    if claims.expired:
        raise SessionExpiredError(f"Refresh token for session {session.id} expired")
    if session.revoked_at is not None:
        raise SessionRevokedError(
            f"Session {session.id} was revoked ({session.revoked_reason})"
        )
    if max_age is not None and utc_now() - session.created_at > max_age:
        session.revoked_at = utc_now()
        session.revoked_reason = REASON_LIFETIME_EXCEEDED
        db.flush()
        raise SessionLifetimeExceededError(
            f"Session {session.id} is older than its {max_age} cap; revoked"
        )
    if (
        claims.token_id != session.current_token_id
        and claims.token_id == session.previous_token_id
        and utc_now() - session.last_rotated_at <= ROTATION_GRACE
    ):
        logger.info(
            "Refresh within the rotation grace for session %s; answering with the current token",
            session.id,
        )
        return _sign_current(session)
    if session.current_token_id != claims.token_id:
        session.revoked_at = utc_now()
        session.revoked_reason = REASON_REUSE
        db.flush()
        logger.warning(
            "Refresh token reuse detected for user %s: session %s revoked",
            session.user_id,
            session.id,
        )
        raise SessionReuseError(f"Session {session.id} saw a rotated-away token; revoked")

    token = _mint_for(session)
    session.last_rotated_at = utc_now()
    db.flush()
    return token


def revoke_session(db: Session, session_id: UUID, *, user_id: UUID, reason: str) -> bool:
    """Revoke one live family belonging to ``user_id``; return whether anything was revoked."""
    session = _load_session(db, session_id)
    if session is None or session.user_id != user_id or session.revoked_at is not None:
        return False
    session.revoked_at = utc_now()
    session.revoked_reason = reason
    db.flush()
    return True


def revoke_all_sessions_for_user(db: Session, user_id: UUID, *, reason: str) -> int:
    """Revoke every live family an account holds and return how many were revoked."""
    revoked = 0
    now = utc_now()
    for session in db.query(UserSession).filter(UserSession.user_id == user_id).all():
        if session.revoked_at is not None:
            continue
        session.revoked_at = now
        session.revoked_reason = reason
        revoked += 1
    if revoked:
        db.flush()
    return revoked


def live_session_user(db: Session, raw_token: str | None) -> UUID | None:
    """Return the account whose unrevoked session this refresh cookie names, if any."""
    claims = session_from_refresh_cookie(raw_token)
    if claims is None or claims.session_id is None:
        return None
    return (
        db.query(UserSession.user_id)
        .filter(
            UserSession.id == claims.session_id,
            UserSession.user_id == claims.subject,
            UserSession.revoked_at.is_(None),
        )
        .scalar()
    )


def session_from_refresh_cookie(raw_token: str | None) -> TokenClaims | None:
    """Decode a refresh cookie for a best-effort revoke, returning ``None`` for any dud."""
    if not raw_token:
        return None
    try:
        return decode_token(raw_token, TokenType.REFRESH)
    except InvalidToken:
        return None


def purge_dead_sessions(db: Session) -> int:
    """Delete session families no token can use any more; return how many were deleted.

    A family is dead once revoked, once its newest refresh token has expired, or, for
    the demo account, once it is older than the demo cap plus one access token's life.
    The grace re-signs the current token without moving ``last_rotated_at``, so expiry
    is measured from ``last_rotated_at`` plus ``ROTATION_GRACE``.
    """
    now = utc_now()
    dead = or_(
        UserSession.revoked_at.is_not(None),
        UserSession.last_rotated_at < now - refresh_ttl() - ROTATION_GRACE,
    )
    try:
        demo_email = demo_user_email()
    except DemoAccountUnsafeError as exc:
        logger.warning("Purging without the demo cap: %s", exc)
        demo_email = None
    if demo_email is not None:
        dead = or_(
            dead,
            and_(
                UserSession.user_id.in_(select(User.id).where(User.email == demo_email)),
                UserSession.created_at < now - demo_session_lifetime() - access_ttl(),
            ),
        )
    return db.execute(delete(UserSession).where(dead)).rowcount
