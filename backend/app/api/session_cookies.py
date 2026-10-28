"""Session cookies and the refusals the public credential routes share."""

from __future__ import annotations

import logging
import os
from uuid import UUID

from fastapi import HTTPException, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.auth import (
    AUTH_SERVICE_UNAVAILABLE_DETAIL,
    JWT_ACCESS_COOKIE,
    JWT_CHALLENGE,
    AuthMode,
    get_auth_mode,
)
from app.core.tokens import access_ttl, issue_access_token, refresh_ttl
from app.models.domain import User

logger = logging.getLogger(__name__)

JWT_REFRESH_COOKIE = "fermplot_refresh"
ACCESS_COOKIE_PATH = "/"
# Path-scoped so the long-lived refresh credential is not sent on every API call.
REFRESH_COOKIE_PATH = "/api/auth"
INVALID_CREDENTIALS_DETAIL = {"code": "invalid_credentials"}
INVALID_REFRESH_DETAIL = {"code": "invalid_refresh_token"}
SESSION_LOGIN_UNAVAILABLE_DETAIL = {"code": "session_login_unavailable"}
INVALID_INVITE_DETAIL = {"code": "invalid_invite"}
INVALID_PASSWORD_RESET_DETAIL = {"code": "invalid_password_reset"}
DEMO_UNAVAILABLE_DETAIL = {"code": "demo_unavailable"}
SIGNED_IN_DETAIL = {"code": "signed_in"}


def cookies_require_https() -> bool:
    """Return whether session cookies must carry the ``Secure`` attribute."""
    return os.getenv("ENV", "production") != "development"


def set_session_cookies(
    response: Response, user_id: UUID, refresh_token: str, *, session_id: UUID
) -> None:
    """Issue a fresh access token and attach it and ``refresh_token`` as httpOnly cookies.

    The refresh token comes from the session service: it must carry the ``jti`` its
    ``user_sessions`` row records as current, or the next refresh is treated as a replay.
    """
    secure = cookies_require_https()
    response.set_cookie(
        JWT_ACCESS_COOKIE,
        issue_access_token(user_id, session_id=session_id),
        # max_age outlives the token on purpose: frontend/src/middleware.ts decides "signed
        # in" from this cookie's presence alone and cannot see the path-scoped refresh
        # cookie, so expiring it with the JWT sent every later navigation to /login.
        max_age=int(max(access_ttl(), refresh_ttl()).total_seconds()),
        path=ACCESS_COOKIE_PATH,
        httponly=True,
        samesite="lax",
        secure=secure,
    )
    response.set_cookie(
        JWT_REFRESH_COOKIE,
        refresh_token,
        max_age=int(refresh_ttl().total_seconds()),
        path=REFRESH_COOKIE_PATH,
        httponly=True,
        samesite="lax",
        secure=secure,
    )


def clear_session_cookies(response: Response) -> None:
    """Expire both session cookies with the attributes they were set under."""
    secure = cookies_require_https()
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


def refused_refresh() -> JSONResponse:
    """Return the 401 that also clears both cookies.

    Dead cookies left in place turn one expired session into a redirect loop.
    """
    response = JSONResponse(
        status_code=status.HTTP_401_UNAUTHORIZED,
        content={"detail": INVALID_REFRESH_DETAIL},
        headers=JWT_CHALLENGE,
    )
    clear_session_cookies(response)
    return response


def require_session_mode() -> None:
    """Refuse to mint session cookies that this deployment would never read.

    Raises:
        HTTPException: 503 when ``AUTH_MODE`` is not ``jwt``.
    """
    if get_auth_mode() != AuthMode.JWT:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=SESSION_LOGIN_UNAVAILABLE_DETAIL,
        )


def find_user_by_email(db: Session, email: str) -> User | None:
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

