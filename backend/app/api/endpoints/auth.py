"""Authentication endpoints: principal introspection and session sign-in."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.session_cookies import (
    DEMO_UNAVAILABLE_DETAIL,
    INVALID_CREDENTIALS_DETAIL,
    JWT_REFRESH_COOKIE,
    SESSION_MODE_RESPONSES,
    SIGNED_IN_DETAIL,
    SignedIn,
    clear_session_cookies,
    find_user_by_email,
    password_allowed,
    publish_session,
    refused_refresh,
    require_session_mode,
    signed_in,
)
from app.auth import (
    InactiveUserError,
    demo_account_problem,
    get_authorization_context,
    resolve_demo_account,
)
from app.core.auth_config import AuthMode, get_auth_mode, privacy_notice_url
from app.core.demo_access import (
    DemoAccountUnsafeError,
    DemoNotConfiguredError,
    demo_configured,
    demo_session_lifetime,
    is_demo_address,
)
from app.core.identity_reads import AuthServiceBusy, auth_service_unavailable, identity_read
from app.core.oidc import provider
from app.core.passwords import (
    MIN_PASSWORD_LENGTH,
    PasswordPolicyError,
    hash_password,
    needs_rehash,
    verify_password,
)
from app.core.rate_limit import AUTH_LIMIT, LOGIN_LIMIT, PASSWORD_SCOPE, limiter
from app.core.tokens import InvalidToken, TokenType, decode_token
from app.db.database import get_db
from app.models.domain import OidcIdentity, SessionRevocationReason, User
from app.schemas.auth import AuthModeResponse, DemoAvailability, LinkedIdentity, Principal
from app.schemas.auth_credentials import LoginRequest
from app.services.global_commands import CommittedRefusal, run_global_command
from app.services.sessions import (
    SessionError,
    SessionLifetimeExceededError,
    SessionReuseError,
    live_session_user,
    revoke_all_sessions_for_user,
    revoke_session,
    rotate_session,
    session_from_refresh_cookie,
    start_session,
)
from app.services.users import lock_user, share_lock_user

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


@router.get("/auth/mode", response_model=AuthModeResponse, response_model_exclude_unset=True)
@limiter.limit(AUTH_LIMIT)
def read_auth_mode(request: Request) -> AuthModeResponse:
    """Return the deployment's authentication mode and privacy notice link before sign-in."""
    result = AuthModeResponse(mode=get_auth_mode(), privacy_notice_url=privacy_notice_url())
    config = provider()
    if config:
        result.oidc = "admin_password_only" if config.admin_password_only else "enabled"
    return result


@router.get("/auth/me", response_model=Principal)
@limiter.limit(AUTH_LIMIT)
def get_current_principal(
    request: Request,
    include_oidc: bool = False,
    current_principal: Principal = Depends(get_authorization_context),
    db: Session = Depends(get_db),
) -> Principal:
    """Return the resolved principal for the current request."""
    if include_oidc and current_principal.credential_type == "session" and provider():
        with identity_read("Could not read institutional login"):
            identity = db.scalar(
                select(OidcIdentity).where(OidcIdentity.user_id == current_principal.id)
            )
        if identity is not None:
            linked = LinkedIdentity(issuer=identity.issuer, subject=identity.subject)
            return current_principal.model_copy(update={"oidc_identity": linked})
    return current_principal


@router.post(
    "/auth/login",
    response_model=Principal,
    responses=SESSION_MODE_RESPONSES,
)
@limiter.shared_limit(LOGIN_LIMIT, scope=PASSWORD_SCOPE)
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
        AuthServiceBusy: 503 ``auth_service_busy`` when the account stayed locked too long.
    """
    require_session_mode()

    def sign_in(_deadline: float) -> SignedIn:
        user = find_user_by_email(db, credentials.email)
        # Verified even when no account matched: verify_password does the same work
        # against a dummy hash, so response timing does not reveal which emails exist.
        verified_hash = user.password_hash if user is not None else None
        verified = verify_password(credentials.password, verified_hash)
        if user is None or not verified or not user.is_active:
            logger.warning(
                "Sign-in refused (user=%s, account_found=%s, verified=%s, active=%s)",
                user.id if user is not None else None,
                user is not None,
                verified,
                user.is_active if user is not None else None,
            )
            raise _invalid_credentials()
        user = lock_user(db, user.id)
        if (
            user is None
            or not user.is_active
            or not password_allowed(db, user)
            or (
                user.password_hash != verified_hash
                and not verify_password(credentials.password, user.password_hash)
            )
        ):
            raise _invalid_credentials()
        _rehash_password_if_needed(user, credentials.password)
        session, refresh_token = start_session(db, user, request=request)
        return signed_in(db, user, session.id, refresh_token)

    session = run_global_command(db, "credential", handler=sign_in, identity_errors=True)
    logger.info("Signed in user %s (session %s)", session.user_id, session.session_id)
    return publish_session(response, session)


def _invalid_credentials() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=INVALID_CREDENTIALS_DETAIL,
    )


@router.post(
    "/auth/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
@limiter.limit(AUTH_LIMIT)
def logout(request: Request, db: Session = Depends(get_db)) -> Response:
    """Clear both session cookies and revoke the refresh-token family behind them.

    Succeeds whether or not the caller held a session, in every ``AUTH_MODE``: reporting
    nothing-to-clear would leak session state to an unauthenticated caller.
    """
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_session_cookies(response)
    claims = session_from_refresh_cookie(request.cookies.get(JWT_REFRESH_COOKIE))
    if claims is not None and claims.session_id is not None:
        session_id = claims.session_id
        try:
            revoked = run_global_command(
                db,
                "credential",
                handler=lambda _deadline: revoke_session(
                    db, session_id, user_id=claims.subject, reason=SessionRevocationReason.LOGOUT
                ),
                identity_errors=True,
            )
        except (AuthServiceBusy, HTTPException) as exc:
            # Cookies are cleared either way; a store that cannot be written must not turn
            # a sign-out into an error.
            logger.warning("Session %s stayed live on logout: %s", session_id, exc)
        else:
            if revoked:
                logger.info("Signed out user %s (session %s)", claims.subject, session_id)
    return response


@router.post(
    "/auth/refresh",
    response_model=Principal,
    responses=SESSION_MODE_RESPONSES,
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
        AuthServiceBusy: 503 ``auth_service_busy`` when the account or family stayed
            locked too long.
    """
    require_session_mode()
    raw_token = request.cookies.get(JWT_REFRESH_COOKIE)
    if raw_token is None or raw_token == "":
        logger.warning("Refresh refused: the request carried no refresh cookie")
        return refused_refresh()

    try:
        claims = decode_token(raw_token, TokenType.REFRESH)
    except InvalidToken as exc:
        logger.warning("Refresh refused: unusable refresh token (%s)", exc)
        return refused_refresh()
    session_id = claims.session_id
    if session_id is None:
        logger.warning("Refresh refused: the token names no session")
        return refused_refresh()

    def rotate(_deadline: float) -> SignedIn:
        # A share lock taken before the family's row keeps User before UserSession, the
        # order password replacement uses, without queueing the demo account's visitors.
        user = share_lock_user(db, claims.subject)
        if user is None or not user.is_active:
            raise InactiveUserError(f"User {claims.subject} is not an active account")
        max_age = None
        if is_demo_address(user.email):
            problem = demo_account_problem(db, user)
            if problem is not None:
                revoke_all_sessions_for_user(
                    db, user.id, reason=SessionRevocationReason.DEMO_UNSAFE
                )
                raise CommittedRefusal(problem)
            max_age = demo_session_lifetime()
        try:
            refresh_token = rotate_session(db, claims, max_age=max_age)
        except (SessionReuseError, SessionLifetimeExceededError) as exc:
            raise CommittedRefusal(str(exc)) from exc
        return signed_in(db, user, session_id, refresh_token)

    try:
        session = run_global_command(
            db, "credential", handler=rotate, identity_errors=True, commit_refusal=True
        )
    except (CommittedRefusal, SessionError, InactiveUserError) as exc:
        logger.warning("Refresh refused for user %s: %s", claims.subject, exc)
        return refused_refresh()
    return publish_session(response, session)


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
        raise auth_service_unavailable() from None
    return DemoAvailability(available=True)


@router.post("/auth/demo", response_model=Principal, responses=SESSION_MODE_RESPONSES)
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
            holds unsafe authority; 503 when session sign-in is not
            configured or the identity store fails.
        AuthServiceBusy: 503 ``auth_service_busy`` when the account stayed locked too long.
    """
    if not demo_configured():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    require_session_mode()

    def start(_deadline: float) -> SignedIn:
        holder = live_session_user(db, request.cookies.get(JWT_REFRESH_COOKIE))
        user = resolve_demo_account(db, lock=True)
        if holder is not None and holder != user.id:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=SIGNED_IN_DETAIL)
        session, refresh_token = start_session(db, user, request=request)
        return signed_in(db, user, session.id, refresh_token)

    try:
        session = run_global_command(db, "credential", handler=start, identity_errors=True)
    except DemoAccountUnsafeError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=DEMO_UNAVAILABLE_DETAIL
        ) from None
    logger.info("Started demo session %s", session.session_id)
    return publish_session(response, session)
