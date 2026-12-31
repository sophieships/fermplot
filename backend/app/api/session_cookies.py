"""Session cookies and the refusals the public credential routes share."""

from __future__ import annotations

import os
from dataclasses import dataclass
from uuid import UUID

from fastapi import HTTPException, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.api.refusals import coded_refusal, refusal_responses
from app.auth import (
    JWT_ACCESS_COOKIE,
    JWT_CHALLENGE,
    _resolve_user_principal,
    resolve_workspace_context,
)
from app.core.auth_config import AuthMode, get_auth_mode
from app.core.identity_reads import identity_read
from app.core.oidc import provider
from app.core.tokens import access_ttl, issue_access_token, refresh_ttl
from app.models.domain import User
from app.schemas.auth import Principal

# Update https://fermplot.com/privacy if the cookies used to keep users signed in change.
JWT_REFRESH_COOKIE = "fermplot_refresh"
ACCESS_COOKIE_PATH = "/"
# Path-scoped so the long-lived refresh credential is not sent on every API call.
REFRESH_COOKIE_PATH = "/api/auth"
INVALID_CREDENTIALS_DETAIL = {"code": "invalid_credentials"}
INVALID_REFRESH_DETAIL = {"code": "invalid_refresh_token"}
SESSION_LOGIN_UNAVAILABLE_DETAIL = {"code": "session_login_unavailable"}
SESSION_MODE_RESPONSES = refusal_responses(
    503, "Session sign-in is off in this deployment", coded_refusal("session_login_unavailable")
)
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
        # max_age outlives the token on purpose: the frontend skips the refresh when a
        # request carries no access cookie, so the cookie must last as long as the session.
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


@dataclass(frozen=True)
class SignedIn:
    """Plain values a credential command read before its commit, to answer after it."""

    user_id: UUID
    session_id: UUID
    refresh_token: str
    principal: Principal


def signed_in(db: Session, user: User, session_id: UUID, refresh_token: str) -> SignedIn:
    """Resolve the principal and capture what the response needs before the commit."""
    principal = resolve_workspace_context(db, _resolve_user_principal(db, user), None)
    return SignedIn(user.id, session_id, refresh_token, principal)


def publish_session(response: Response, session: SignedIn) -> Principal:
    """Attach a committed session's cookies and return its principal."""
    set_session_cookies(
        response, session.user_id, session.refresh_token, session_id=session.session_id
    )
    return session.principal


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


def password_allowed(db: Session, user: User) -> bool:
    config = provider()
    return (
        not config
        or not config.admin_password_only
        or "admin" in _resolve_user_principal(db, user).platform_roles
    )


def find_user_by_email(db: Session, email: str) -> User | None:
    """Look up a sign-in candidate by its normalized email address.

    Raises:
        AuthServiceBusy: If the read timed out.
        HTTPException: 503 if the identity store cannot be read.
    """
    with identity_read("Failed to resolve a sign-in candidate"):
        return db.query(User).filter(User.email == email).first()
