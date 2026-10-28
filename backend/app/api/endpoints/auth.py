"""Authentication endpoints: principal introspection and session sign-in."""

from __future__ import annotations

import logging
from datetime import timedelta
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.session_cookies import (
    DEMO_UNAVAILABLE_DETAIL,
    INVALID_CREDENTIALS_DETAIL,
    JWT_REFRESH_COOKIE,
    SIGNED_IN_DETAIL,
    clear_session_cookies,
    find_user_by_email,
    refused_refresh,
    require_session_mode,
    set_session_cookies,
)
from app.core.identity_reads import AUTH_SERVICE_UNAVAILABLE_DETAIL
from app.core.auth import (
    AuthMode,
    InactiveUserError,
    _load_token_user,
    _resolve_user_principal,
    get_auth_mode,
    get_principal_context,
    resolve_workspace_context,
)
from app.core.demo_access import (
    DemoAccountUnsafeError,
    DemoNotConfiguredError,
    demo_account_problem,
    demo_configured,
    demo_session_lifetime,
    is_demo_address,
    resolve_demo_account,
)
from app.core.passwords import (
    MIN_PASSWORD_LENGTH,
    PasswordPolicyError,
    hash_password,
    needs_rehash,
    verify_password,
)
from app.core.rate_limit import AUTH_LIMIT, LOGIN_LIMIT, _get_client_ip, limiter
from app.core.tokens import InvalidToken, TokenType, decode_token
from app.db.database import get_db
from app.models.domain import User
from app.schemas.auth import DemoAvailability, Principal
from app.schemas.auth_credentials import LoginRequest
from app.services.sessions import (
    REASON_DEMO_UNSAFE,
    REASON_LOGOUT,
    SessionError,
    live_session_user,
    revoke_all_sessions_for_user,
    revoke_session,
    rotate_session,
    session_from_refresh_cookie,
    start_session,
)
from app.services.users import lock_user

logger = logging.getLogger(__name__)

router = APIRouter()


def _rehash_password_if_needed(user: User, raw_password: str) -> None:
    """Upgrade a hash inside the login transaction, preserving legacy short passwords."""
    if not needs_rehash(user.password_hash):
        return
    try:
        user.password_hash = hash_password(raw_password)
    except PasswordPolicyError:
        logger.warning(
            "Kept the existing hash for user %s: its password is below the current "
            "%d-character floor, so it cannot be rehashed. This recurs on every "
            "sign-in until an admin sets a new password via PATCH /api/users/%s",
            user.id,
            MIN_PASSWORD_LENGTH,
            user.id,
        )


def _session_cap(db: Session, user_id: UUID) -> timedelta | None:
    """Return how long a session of this account may be refreshed, or ``None`` for no cap.

    Raises:
        DemoAccountUnsafeError: If this is the demo account and it no longer passes the
            check ``POST /api/auth/demo`` makes before serving it.
    """
    user = db.query(User).filter(User.id == user_id).first()
    if user is None or not is_demo_address(user.email):
        return None
    problem = demo_account_problem(db, user)
    if problem is not None:
        raise DemoAccountUnsafeError(problem)
    return demo_session_lifetime()


@router.get("/auth/me", response_model=Principal)
@limiter.limit(AUTH_LIMIT)
def get_current_principal(
    request: Request,
    current_principal: Principal = Depends(get_principal_context),
    db: Session = Depends(get_db),
) -> Principal:
    """Return the resolved principal for the current request."""
    return current_principal


@router.post(
    "/auth/login",
    response_model=Principal,
)
@limiter.limit(LOGIN_LIMIT)
def login(
    request: Request,
    response: Response,
    credentials: LoginRequest,
    db: Session = Depends(get_db),
) -> Principal:
    """Verify a password and start a cookie session.

    Raises:
        HTTPException: 401 ``invalid_credentials``, identically for a wrong password, an
            unknown email and a deactivated account, so sign-in cannot enumerate accounts.
            503 when session sign-in is not configured or the identity store is unreadable.
    """
    require_session_mode()
    user = find_user_by_email(db, credentials.email)
    # Verified even when no account matched: verify_password does the same work
    # against a dummy hash, so response timing does not reveal which emails exist.
    verified_hash = user.password_hash if user else None
    verified = verify_password(credentials.password, verified_hash)
    if user is None or not verified or not user.is_active:
        # Keyed on the limiter's own key, not the socket peer: behind nginx every request
        # has the same peer.
        logger.warning(
            "Sign-in refused from %s for %s (account_found=%s, verified=%s, active=%s)",
            _get_client_ip(request),
            user.id if user is not None else credentials.email,
            user is not None,
            verified,
            user.is_active if user is not None else None,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=INVALID_CREDENTIALS_DETAIL,
        )

    try:
        user = lock_user(db, user.id)
        if user is None or not user.is_active or (
            user.password_hash != verified_hash
            and not verify_password(credentials.password, user.password_hash)
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=INVALID_CREDENTIALS_DETAIL,
            )
        _rehash_password_if_needed(user, credentials.password)
        principal = _resolve_user_principal(db, user)
        session, refresh_token = start_session(db, user, request=request)
        db.commit()
    except SQLAlchemyError:
        # Fail now: a session whose family was never written would be refused on its
        # first refresh, so cookies issued here would die in fifteen minutes.
        db.rollback()
        logger.exception("Failed to persist a sign-in session")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=AUTH_SERVICE_UNAVAILABLE_DETAIL,
        ) from None
    set_session_cookies(response, user.id, refresh_token, session_id=session.id)
    logger.info("Signed in user %s (session %s)", user.id, session.id)
    return resolve_workspace_context(db, principal, None)


@router.post(
    "/auth/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
@limiter.limit(AUTH_LIMIT)
def logout(request: Request, db: Session = Depends(get_db)) -> Response:
    """Clear both session cookies and revoke the refresh-token family behind them.

    Succeeds whether or not the caller held a session, in every ``AUTH_MODE``: reporting
    nothing-to-clear would leak session state to an unauthenticated caller. Access tokens
    already issued stay valid until they expire; deactivate the account to cut it off.
    """
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_session_cookies(response)
    claims = session_from_refresh_cookie(request.cookies.get(JWT_REFRESH_COOKIE))
    if claims is not None and claims.session_id is not None:
        try:
            if revoke_session(db, claims.session_id, user_id=claims.subject, reason=REASON_LOGOUT):
                db.commit()
                logger.info("Signed out user %s (session %s)", claims.subject, claims.session_id)
        except SQLAlchemyError:
            # Cookies are cleared either way; a store that cannot be written must not turn
            # a sign-out into an error.
            db.rollback()
            logger.exception("Failed to revoke session %s on logout", claims.session_id)
    return response


@router.post(
    "/auth/refresh",
    response_model=Principal,
)
@limiter.limit(AUTH_LIMIT)
def refresh_session(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> Principal | JSONResponse:
    """Rotate the session cookies from a valid refresh token.

    Only the family's current refresh token is honoured (#510): a token that was rotated
    away and presented again is a replay, and the whole family is revoked. Every refusal
    is the same opaque 401.

    Raises:
        HTTPException: 503 when session sign-in is not configured or the identity store
            cannot be read.
    """
    require_session_mode()
    raw_token = request.cookies.get(JWT_REFRESH_COOKIE)
    if not raw_token:
        logger.warning("Refresh refused: the request carried no refresh cookie")
        return refused_refresh()

    try:
        claims = decode_token(raw_token, TokenType.REFRESH)
    except InvalidToken as exc:
        logger.warning("Refresh refused: unusable refresh token (%s)", exc)
        return refused_refresh()

    try:
        refresh_token = rotate_session(db, claims, max_age=_session_cap(db, claims.subject))
        # Committed before the user lookup below can fail: a detected reuse must stay
        # revoked and a rotation must stay rotated.
        db.commit()
    except SessionError as exc:
        db.commit()
        logger.warning("Refresh refused for user %s: %s", claims.subject, exc)
        return refused_refresh()
    except DemoAccountUnsafeError as exc:
        db.rollback()
        revoke_all_sessions_for_user(db, claims.subject, reason=REASON_DEMO_UNSAFE)
        db.commit()
        logger.warning("Refresh refused for demo user %s: %s", claims.subject, exc)
        return refused_refresh()
    except SQLAlchemyError:
        db.rollback()
        logger.exception("Failed to rotate session %s", claims.session_id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=AUTH_SERVICE_UNAVAILABLE_DETAIL,
        ) from None

    try:
        user = _load_token_user(db, claims.subject)
    except InactiveUserError:
        logger.warning("Refresh refused: user %s is deactivated", claims.subject)
        return refused_refresh()
    if user is None:
        logger.warning("Refresh refused: token names unknown user %s", claims.subject)
        return refused_refresh()

    principal = _resolve_user_principal(db, user)
    assert claims.session_id is not None
    set_session_cookies(response, user.id, refresh_token, session_id=claims.session_id)
    return resolve_workspace_context(db, principal, None)


@router.get("/auth/demo", response_model=DemoAvailability)
@limiter.limit(AUTH_LIMIT)
def get_demo_availability(request: Request, db: Session = Depends(get_db)) -> DemoAvailability:
    """Say whether ``POST /api/auth/demo`` would start a session right now.

    Raises:
        HTTPException: 503 if the identity store cannot be read.
    """
    if get_auth_mode() != AuthMode.JWT:
        return DemoAvailability(available=False)
    try:
        resolve_demo_account(db)
    except (DemoNotConfiguredError, DemoAccountUnsafeError):
        return DemoAvailability(available=False)
    except SQLAlchemyError:
        logger.exception("Failed to resolve the demo account")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=AUTH_SERVICE_UNAVAILABLE_DETAIL,
        ) from None
    return DemoAvailability(available=True)


@router.post("/auth/demo", response_model=Principal)
@limiter.limit(LOGIN_LIMIT)
def start_demo_session(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> Principal:
    """Start a session for the read-only demo account, without credentials.

    Raises:
        HTTPException: 404 when ``DEMO_USER_EMAIL`` is unset; 409 ``signed_in`` when the
            request carries a live session of another account, which a link to ``/demo``
            must not replace; 503 ``demo_unavailable``, with no cookies, when the account
            could do more than view one workspace; 503 when session sign-in is not
            configured or the identity store fails.
    """
    if not demo_configured():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    require_session_mode()
    try:
        holder = live_session_user(db, request.cookies.get(JWT_REFRESH_COOKIE))
        user = resolve_demo_account(db, lock=True)
        if holder is not None and holder != user.id:
            db.rollback()
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=SIGNED_IN_DETAIL)
        principal = _resolve_user_principal(db, user)
        session, refresh_token = start_session(db, user, request=request)
        db.commit()
    except DemoAccountUnsafeError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=DEMO_UNAVAILABLE_DETAIL
        ) from None
    except SQLAlchemyError:
        db.rollback()
        logger.exception("Failed to persist a demo session")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=AUTH_SERVICE_UNAVAILABLE_DETAIL,
        ) from None
    set_session_cookies(response, user.id, refresh_token, session_id=session.id)
    logger.info(
        "Started demo session %s from %s", session.id, _get_client_ip(request)
    )
    return resolve_workspace_context(db, principal, None)
