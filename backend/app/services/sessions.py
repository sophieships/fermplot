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

from sqlalchemy import ColumnElement, and_, delete, false, not_, or_, select, update
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.core.auth import ROTATION_GRACE, session_live
from app.core.clock import statement_time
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
)
from app.db.results import affected_rows
from app.models.domain import SessionRevocationReason, User, UserSession

logger = logging.getLogger(__name__)

MAX_USER_AGENT_LENGTH = 255
MAX_IP_LENGTH = 45


class SessionError(Exception):
    """Base for every reason a refresh token is not honoured by its family."""


class SessionUnknownError(SessionError):
    """The token names a session that does not exist (or belongs to another account)."""


class SessionRevokedError(SessionError):
    """The family was revoked earlier — by logout, a password change, or a detected reuse."""


class SessionExpiredError(SessionError):
    """The refresh token, or the family's refresh window, ran out."""


class SessionLifetimeExceededError(SessionError):
    """The family is older than the account's session cap; presenting it revoked it."""


class SessionReuseError(SessionError):
    """The token was rotated away already; presenting it revoked the family just now."""


def _rotated_within_grace() -> ColumnElement[bool]:
    return UserSession.last_rotated_at >= statement_time() - ROTATION_GRACE


def _started_before(age: timedelta) -> ColumnElement[bool]:
    return UserSession.created_at < statement_time() - age


def _truncate(value: str | None, limit: int) -> str | None:
    if value is None:
        return None
    return value[:limit]


def start_session(db: Session, user: User, *, request: Request | None) -> tuple[UserSession, str]:
    """Open a new session family for a sign-in; return the flushed row and first refresh token."""
    session = UserSession(
        id=uuid4(),
        user_id=user.id,
        created_at=statement_time(),
        last_rotated_at=statement_time(),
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


def rotate_session(db: Session, claims: TokenClaims, *, max_age: timedelta | None = None) -> str:
    """Exchange a presented refresh token for the family's next one.

    ``max_age`` caps how long after it started the family may still be refreshed.

    Returns:
        The next encoded refresh token, or the current one without rotating
        when the presented token was retired within ``ROTATION_GRACE``.

    Raises:
        SessionUnknownError: If no row matches ``claims.session_id`` and subject.
        SessionExpiredError: If the token expired before the family's row was locked,
            or the family is past its refresh window.
        SessionRevokedError: If the family was already revoked.
        SessionLifetimeExceededError: If the family is older than ``max_age``; the
            family is revoked before this is raised.
        SessionReuseError: If the ``jti`` is neither current nor inside the
            grace; the family is revoked before this is raised.
    """
    row = (
        db.query(
            UserSession,
            session_live(),
            _rotated_within_grace(),
            _started_before(max_age) if max_age is not None else false(),
        )
        .filter(UserSession.id == claims.session_id)
        .populate_existing()
        .with_for_update()
        .first()
    )
    session, live, in_grace, over_cap = row if row is not None else (None, False, False, False)
    if session is None or session.user_id != claims.subject:
        raise SessionUnknownError(f"Refresh token names unknown session {claims.session_id}")
    if claims.expired:
        raise SessionExpiredError(f"Refresh token for session {session.id} expired")
    if session.revoked_at is not None:
        raise SessionRevokedError(f"Session {session.id} was revoked ({session.revoked_reason})")
    if not live:
        raise SessionExpiredError(f"Session {session.id} outlived its refresh window")
    if over_cap:
        session.revoked_at = statement_time()
        session.revoked_reason = SessionRevocationReason.LIFETIME_EXCEEDED
        db.flush()
        raise SessionLifetimeExceededError(
            f"Session {session.id} is older than its {max_age} cap; revoked"
        )
    if (
        claims.token_id != session.current_token_id
        and claims.token_id == session.previous_token_id
        and in_grace
    ):
        logger.info(
            "Refresh within the rotation grace for session %s; answering with the current token",
            session.id,
        )
        return _sign_current(session)
    if session.current_token_id != claims.token_id:
        session.revoked_at = statement_time()
        session.revoked_reason = SessionRevocationReason.REUSE_DETECTED
        db.flush()
        logger.warning(
            "Refresh token reuse detected for user %s: session %s revoked",
            session.user_id,
            session.id,
        )
        raise SessionReuseError(f"Session {session.id} saw a rotated-away token; revoked")

    token = _mint_for(session)
    session.last_rotated_at = statement_time()
    db.flush()
    return token


def revoke_session(
    db: Session, session_id: UUID, *, user_id: UUID, reason: SessionRevocationReason
) -> bool:
    """Revoke one live family belonging to ``user_id``; return whether anything was revoked."""
    session = _load_session(db, session_id)
    if session is None or session.user_id != user_id or session.revoked_at is not None:
        return False
    session.revoked_at = statement_time()
    session.revoked_reason = reason
    db.flush()
    return True


def revoke_all_sessions_for_user(
    db: Session, user_id: UUID, *, reason: SessionRevocationReason
) -> int:
    """Revoke every live family an account holds and return how many were revoked.

    A family revoked already keeps its first reason, even when that revocation commits
    while this one waits for the row.
    """
    return affected_rows(
        db.execute(
            update(UserSession)
            .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
            .values(revoked_at=statement_time(), revoked_reason=reason)
            .execution_options(synchronize_session="fetch")
        )
    )


def live_session_user(db: Session, raw_token: str | None) -> UUID | None:
    """Return the account whose live session this refresh cookie names, if any."""
    claims = session_from_refresh_cookie(raw_token)
    if claims is None or claims.session_id is None:
        return None
    return (
        db.query(UserSession.user_id)
        .filter(
            UserSession.id == claims.session_id,
            UserSession.user_id == claims.subject,
            session_live(),
        )
        .scalar()
    )


def session_from_refresh_cookie(raw_token: str | None) -> TokenClaims | None:
    """Decode a refresh cookie for a best-effort revoke, returning ``None`` for any dud."""
    if raw_token is None or raw_token == "":
        return None
    try:
        return decode_token(raw_token, TokenType.REFRESH)
    except InvalidToken:
        return None


def purge_dead_sessions(db: Session) -> int:
    """Delete session families no token can use any more; return how many were deleted.

    A family is dead once it is no longer live or, for the demo account, once it is
    older than the demo cap plus one access token's life.
    Update https://fermplot.com/privacy if sign-in record retention changes.
    """
    dead = not_(session_live())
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
                _started_before(demo_session_lifetime() + access_ttl()),
            ),
        )
    return affected_rows(db.execute(delete(UserSession).where(dead)))
