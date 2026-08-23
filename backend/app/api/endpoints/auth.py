"""Authentication endpoints: principal introspection and session sign-in."""

from __future__ import annotations

import logging
import os
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.auth import (
    AUTH_SERVICE_UNAVAILABLE_DETAIL,
    JWT_ACCESS_COOKIE,
    JWT_CHALLENGE,
    AuthMode,
    InactiveUserError,
    _load_token_user,
    _resolve_user_principal,
    get_auth_mode,
    get_principal_context,
    resolve_workspace_context,
)
from app.core.origins import require_trusted_origin
from app.core.passwords import (
    MIN_PASSWORD_LENGTH,
    PasswordPolicyError,
    hash_password,
    needs_rehash,
    verify_password,
)
from app.core.rate_limit import AUTH_LIMIT, LOGIN_LIMIT, _get_client_ip, limiter
from app.core.tokens import (
    InvalidToken,
    TokenType,
    access_ttl,
    decode_token,
    issue_access_token,
    issue_refresh_token,
    refresh_ttl,
)
from app.db.database import get_db
from app.models.domain import User
from app.schemas.auth import Principal
from app.schemas.auth_credentials import LoginRequest

logger = logging.getLogger(__name__)

router = APIRouter()

JWT_REFRESH_COOKIE = "fermplot_refresh"
ACCESS_COOKIE_PATH = "/"
# The refresh token is scoped to the auth routes so the long-lived credential is
# not attached to every ordinary API call.
REFRESH_COOKIE_PATH = "/api/auth"
INVALID_CREDENTIALS_DETAIL = {"code": "invalid_credentials"}
INVALID_REFRESH_DETAIL = {"code": "invalid_refresh_token"}
SESSION_LOGIN_UNAVAILABLE_DETAIL = {"code": "session_login_unavailable"}


def _cookies_require_https() -> bool:
    """Return whether session cookies must carry the ``Secure`` attribute."""
    return os.getenv("ENV", "production") != "development"


def _set_session_cookies(response: Response, user_id: UUID) -> None:
    """Issue a fresh access/refresh pair and attach both as httpOnly cookies."""
    secure = _cookies_require_https()
    response.set_cookie(
        JWT_ACCESS_COOKIE,
        issue_access_token(user_id),
        max_age=int(access_ttl().total_seconds()),
        path=ACCESS_COOKIE_PATH,
        httponly=True,
        samesite="lax",
        secure=secure,
    )
    response.set_cookie(
        JWT_REFRESH_COOKIE,
        issue_refresh_token(user_id),
        max_age=int(refresh_ttl().total_seconds()),
        path=REFRESH_COOKIE_PATH,
        httponly=True,
        samesite="lax",
        secure=secure,
    )


def _clear_session_cookies(response: Response) -> None:
    """Expire both session cookies with the attributes they were set under."""
    secure = _cookies_require_https()
    for name, path in (
        (JWT_ACCESS_COOKIE, ACCESS_COOKIE_PATH),
        (JWT_REFRESH_COOKIE, REFRESH_COOKIE_PATH),
    ):
        response.delete_cookie(
            name,
            path=path,
            httponly=True,
            samesite="lax",
            secure=secure,
        )


def _refused_refresh() -> JSONResponse:
    """Return the 401 that also clears both cookies.

    A client whose refresh failed must stop resending it; leaving the dead
    cookies in place is what turns one expired session into a redirect loop.
    """
    response = JSONResponse(
        status_code=status.HTTP_401_UNAUTHORIZED,
        content={"detail": INVALID_REFRESH_DETAIL},
        headers=JWT_CHALLENGE,
    )
    _clear_session_cookies(response)
    return response


def _require_session_mode() -> None:
    """Refuse to mint session cookies that this deployment would never read.

    Raises:
        HTTPException: 503 when ``AUTH_MODE`` is not ``jwt``, where session
            cookies are inert and issuing them would need a signing secret the
            deployment has no reason to configure.
    """
    if get_auth_mode() != AuthMode.JWT:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=SESSION_LOGIN_UNAVAILABLE_DETAIL,
        )


def _find_user_by_email(db: Session, email: str) -> User | None:
    """Look up a sign-in candidate by its normalized email address.

    Raises:
        HTTPException: 503 if the identity store cannot be read.
    """
    try:
        return db.query(User).filter(User.email == email).first()
    except SQLAlchemyError:
        logger.exception("Failed to resolve a sign-in candidate")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=AUTH_SERVICE_UNAVAILABLE_DETAIL,
        ) from None


def _rehash_password_if_needed(db: Session, user: User, raw_password: str) -> None:
    """Replace a stored hash made with superseded parameters, best effort.

    A sign-in that has already succeeded must not fail because the upgrade did,
    so every failure here is logged and swallowed.
    """
    if not needs_rehash(user.password_hash):
        return
    try:
        user.password_hash = hash_password(raw_password)
        db.commit()
    except PasswordPolicyError:
        db.rollback()
        # Permanent and recurring, not a one-off: this fires on every sign-in
        # for that account until someone changes the password, so the log has to
        # name the remedy.
        logger.warning(
            "Kept the existing hash for user %s: its password is below the current "
            "%d-character floor, so it cannot be rehashed. This recurs on every "
            "sign-in until an admin sets a new password via PATCH /api/users/%s",
            user.id,
            MIN_PASSWORD_LENGTH,
            user.id,
        )
    except SQLAlchemyError:
        db.rollback()
        logger.exception("Failed to store an upgraded password hash for user %s", user.id)


@router.get("/auth/me", response_model=Principal)
@limiter.limit(AUTH_LIMIT)
async def get_current_principal(
    request: Request,
    current_principal: Principal = Depends(get_principal_context),
) -> Principal:
    """Return the resolved principal for the current request."""
    return current_principal


@router.post(
    "/auth/login",
    response_model=Principal,
    dependencies=[Depends(require_trusted_origin)],
)
@limiter.limit(LOGIN_LIMIT)
async def login(
    request: Request,
    response: Response,
    credentials: LoginRequest,
    db: Session = Depends(get_db),
) -> Principal:
    """Verify a password and start a cookie session.

    Returns the same principal shape as ``GET /api/auth/me`` so the client can
    populate its state without a second round trip.

    Raises:
        HTTPException: 401 ``invalid_credentials`` — identically for a wrong
            password, an unknown email, and a deactivated account, so sign-in
            cannot be used to enumerate accounts. 503 when session sign-in is
            not configured or the identity store cannot be read.
    """
    _require_session_mode()
    user = _find_user_by_email(db, credentials.email)
    # Verified even when no account matched: verify_password does the same work
    # against a dummy hash, so response timing does not reveal which emails exist.
    verified = verify_password(credentials.password, user.password_hash if user else None)
    if user is None or not verified or not user.is_active:
        # Names the client using the limiter's own key, not the socket peer:
        # behind nginx every request has the same peer, so the log would say
        # nothing about who to block, and it would not agree with the entity the
        # login limit actually throttles. The account is identified by ID once
        # one is found, and the submitted address echoed only when none is —
        # the case where an operator needs to see what was typed. `active`
        # separates "correct password, deactivated account" from a wrong
        # password, which the deliberately opaque 401 cannot.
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

    _rehash_password_if_needed(db, user, credentials.password)
    principal = _resolve_user_principal(db, user)
    _set_session_cookies(response, user.id)
    logger.info("Signed in user %s", user.id)
    return resolve_workspace_context(db, principal, None)


@router.post(
    "/auth/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    dependencies=[Depends(require_trusted_origin)],
)
@limiter.limit(AUTH_LIMIT)
async def logout(request: Request) -> Response:
    """Clear both session cookies.

    Succeeds whether or not the caller held a session, and in every
    ``AUTH_MODE``: signing out must be idempotent, and reporting that there was
    nothing to clear would tell an unauthenticated caller something it has no
    business learning.

    **This clears the browser's cookies; it does not revoke the tokens.** There
    is no server-side session store (GitHub issue #510), so a copy of the access
    token already taken stays valid for its TTL and a copy of the refresh token
    until its own expiry. To cut an account off immediately, deactivate it —
    principal resolution re-reads ``is_active`` on every request.
    """
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    _clear_session_cookies(response)
    return response


@router.post(
    "/auth/refresh",
    response_model=Principal,
    dependencies=[Depends(require_trusted_origin)],
)
@limiter.limit(AUTH_LIMIT)
async def refresh_session(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> Principal | JSONResponse:
    """Rotate the session cookies from a valid refresh token.

    Issues a new access *and* refresh token and resets both cookies, returning
    the refreshed principal.

    **Reuse detection is deliberately not implemented.** Rotation alone does not
    revoke the copy a thief holds: without a persisted token store there is
    nothing to compare a presented token against, so a stolen refresh token stays
    valid until it expires and the previous one keeps working after a rotation.
    Tracked in GitHub issue #510; do not read rotation here as protection against
    replay.

    Raises:
        HTTPException: 503 when session sign-in is not configured for this
            deployment, or when the identity store cannot be read.
    """
    _require_session_mode()
    raw_token = request.cookies.get(JWT_REFRESH_COOKIE)
    if not raw_token:
        logger.warning("Refresh refused: the request carried no refresh cookie")
        return _refused_refresh()

    try:
        claims = decode_token(raw_token, TokenType.REFRESH)
    except InvalidToken as exc:
        # Opaque to the client, legible to an operator: an expired session and a
        # replayed access token are one line apart and look identical otherwise.
        logger.warning("Refresh refused: unusable refresh token (%s)", exc)
        return _refused_refresh()

    try:
        user = _load_token_user(db, claims.subject)
    except InactiveUserError:
        logger.warning("Refresh refused: user %s is deactivated", claims.subject)
        return _refused_refresh()
    if user is None:
        logger.warning("Refresh refused: token names unknown user %s", claims.subject)
        return _refused_refresh()

    principal = _resolve_user_principal(db, user)
    _set_session_cookies(response, user.id)
    return resolve_workspace_context(db, principal, None)
