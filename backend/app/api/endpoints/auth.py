"""Authentication endpoints: principal introspection and session sign-in."""

from __future__ import annotations

import logging
import os
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.auth import (
    AUTH_SERVICE_UNAVAILABLE_DETAIL,
    JWT_ACCESS_COOKIE,
    AuthMode,
    _resolve_user_principal,
    get_auth_mode,
    get_principal_context,
    resolve_workspace_context,
)
from app.core.origins import require_trusted_origin
from app.core.passwords import (
    PasswordPolicyError,
    hash_password,
    needs_rehash,
    verify_password,
)
from app.core.rate_limit import AUTH_LIMIT, LOGIN_LIMIT, limiter
from app.core.tokens import (
    access_ttl,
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
        logger.warning(
            "Kept the existing hash for user %s: the password it accepts is outside "
            "the current length policy",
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
        logger.warning(
            "Sign-in refused for %s (account_found=%s, verified=%s)",
            credentials.email,
            user is not None,
            verified,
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

    Succeeds whether or not the caller held a session: signing out must be
    idempotent, and reporting that there was nothing to clear would tell an
    unauthenticated caller something it has no business learning.
    """
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    _clear_session_cookies(response)
    return response
