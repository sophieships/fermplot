"""Persisted refresh-token families: start, rotate, notice reuse, revoke.

Rotation on its own revokes nothing (GitHub issue #510): a refresh token that
has been rotated away still validates until its own ``exp``, so a thief's copy
keeps working alongside the victim's. The ``user_sessions`` row is what rotation
is compared against. Each family has exactly one *current* refresh ``jti``;
presenting any other ``jti`` from the same family is the signal that the token
leaked, and the answer is to revoke the whole family — the legitimate holder is
signed out too, because a leak must not leave the thief signed in.

One token back is tolerated for a moment. A browser with two tabs open can send
two refreshes with the same token before either response's ``Set-Cookie`` has
landed; the second arrives with a ``jti`` the family has just moved past. That
is not a leak, and reading it as one would sign people out for opening a second
tab. So the most recently retired ``jti`` is honoured for ``ROTATION_GRACE``
after the rotation, and answered with the *current* token rather than a new
one — the family still has exactly one current ``jti``. A thief who replays
inside that window gets the same current token the victim holds, so the window
is short; outside it, or two rotations back, a replay revokes the family.

These helpers flush but never commit; the endpoint owns the transaction. They
are also deliberately free of ``UPDATE ... WHERE`` bulk statements: the rows per
user are few, and attribute writes are what the unit suite's in-memory doubles
can evaluate with real operators.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy.orm import Session
from starlette.requests import Request

from app.core.rate_limit import _get_client_ip
from app.core.tokens import (
    InvalidToken,
    TokenClaims,
    TokenType,
    decode_token,
    issue_refresh_token,
)
from app.models.domain import User, UserSession

logger = logging.getLogger(__name__)

# How long the token a rotation just retired is still answered with the current
# one. Long enough to cover two tabs racing the same refresh; short enough that
# a replayed copy is useless minutes later.
ROTATION_GRACE = timedelta(seconds=60)

MAX_USER_AGENT_LENGTH = 255
MAX_IP_LENGTH = 45

REASON_LOGOUT = "logout"
REASON_REUSE = "reuse_detected"
REASON_PASSWORD_CHANGED = "password_changed"
REASON_DEACTIVATED = "deactivated"


class SessionError(Exception):
    """Base for every reason a refresh token is not honoured by its family."""


class SessionUnknownError(SessionError):
    """The token names a session that does not exist (or belongs to another account)."""


class SessionRevokedError(SessionError):
    """The family was revoked earlier — by logout, a password change, or a detected reuse."""


class SessionReuseError(SessionError):
    """The token was rotated away already; presenting it revoked the family just now."""


def _now() -> datetime:
    return datetime.now(UTC)


def _truncate(value: str | None, limit: int) -> str | None:
    if value is None:
        return None
    return value[:limit]


def start_session(db: Session, user: User, *, request: Request | None) -> tuple[UserSession, str]:
    """Open a new session family for a sign-in and mint its first refresh token.

    Args:
        db: The caller's session; the row is flushed, not committed.
        user: The account signing in.
        request: The HTTP request, for the operator-facing user agent and
            address; ``None`` for a non-HTTP caller.

    Returns:
        The new row and the encoded refresh token bound to it.
    """
    session = UserSession(
        id=uuid4(),
        user_id=user.id,
        created_at=_now(),
        last_rotated_at=_now(),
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
    """Mint a refresh token whose jti is the family's current one.

    The row's value is written first and the token signed to match it, so the
    two can never disagree by a crash between them in the wrong order.
    """
    session.previous_token_id = session.current_token_id
    session.current_token_id = uuid4().hex
    return _sign_current(session)


def _sign_current(session: UserSession) -> str:
    """Sign a refresh token carrying the family's current ``jti``."""
    return issue_refresh_token(
        session.user_id, session_id=session.id, token_id=session.current_token_id
    )


def _load_session(db: Session, session_id: UUID) -> UserSession | None:
    return db.query(UserSession).filter(UserSession.id == session_id).first()


def rotate_session(db: Session, claims: TokenClaims) -> str:
    """Exchange a presented refresh token for the family's next one.

    Args:
        db: The caller's session.
        claims: The decoded refresh token.

    Returns:
        The family's next encoded refresh token; the presented one is now dead.
        When the presented token is the one retired by a rotation within
        ``ROTATION_GRACE`` (two tabs racing), the *current* token is returned
        instead and nothing rotates — see the module docstring.

    Raises:
        SessionUnknownError: If no row matches ``claims.session_id`` and the
            token's subject.
        SessionRevokedError: If the family was revoked before this call.
        SessionReuseError: If the presented ``jti`` is neither the family's
            current one nor the just-retired one inside the grace. The family
            is revoked before this is raised — the next holder of the current
            token is refused too.
    """
    session = _load_session(db, claims.session_id) if claims.session_id else None
    if session is None or session.user_id != claims.subject:
        raise SessionUnknownError(f"Refresh token names unknown session {claims.session_id}")
    if session.revoked_at is not None:
        raise SessionRevokedError(
            f"Session {session.id} was revoked ({session.revoked_reason})"
        )
    if (
        claims.token_id != session.current_token_id
        and claims.token_id == session.previous_token_id
        and _now() - session.last_rotated_at <= ROTATION_GRACE
    ):
        logger.info(
            "Refresh within the rotation grace for session %s; answering with the current token",
            session.id,
        )
        return _sign_current(session)
    if session.current_token_id != claims.token_id:
        session.revoked_at = _now()
        session.revoked_reason = REASON_REUSE
        db.flush()
        logger.warning(
            "Refresh token reuse detected for user %s: session %s revoked",
            session.user_id,
            session.id,
        )
        raise SessionReuseError(f"Session {session.id} saw a rotated-away token; revoked")

    token = _mint_for(session)
    session.last_rotated_at = _now()
    db.flush()
    return token


def revoke_session(db: Session, session_id: UUID, *, user_id: UUID, reason: str) -> bool:
    """Revoke one family, if it exists, belongs to ``user_id``, and is still live.

    Returns:
        Whether a live session was revoked. ``False`` is not an error: a logout
        presenting a dead token has nothing to do and still succeeds.
    """
    session = _load_session(db, session_id)
    if session is None or session.user_id != user_id or session.revoked_at is not None:
        return False
    session.revoked_at = _now()
    session.revoked_reason = reason
    db.flush()
    return True


def revoke_all_sessions_for_user(db: Session, user_id: UUID, *, reason: str) -> int:
    """Revoke every live family an account holds — the "sign out everywhere".

    Called when the password changes (by an admin, through an invite, or a
    reset) and when the account is deactivated. Deactivation is already
    enforced at every request by principal resolution; revoking here means the
    refresh tokens stop being renewable rather than merely useless.

    Returns:
        How many live sessions were revoked.
    """
    revoked = 0
    now = _now()
    for session in db.query(UserSession).filter(UserSession.user_id == user_id).all():
        if session.revoked_at is not None:
            continue
        session.revoked_at = now
        session.revoked_reason = reason
        revoked += 1
    if revoked:
        db.flush()
    return revoked


def session_from_refresh_cookie(raw_token: str | None) -> TokenClaims | None:
    """Decode a refresh cookie for a best-effort revoke, returning ``None`` for any dud.

    Logout must succeed whatever cookie it was given; this only asks whether
    there is a live family to close.
    """
    if not raw_token:
        return None
    try:
        return decode_token(raw_token, TokenType.REFRESH)
    except InvalidToken:
        return None
