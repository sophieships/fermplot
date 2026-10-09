"""Authentication endpoints: principal introspection and session sign-in."""

from __future__ import annotations

import logging
import os
from datetime import timedelta
from uuid import UUID

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Query,
    Request,
    Response,
    status,
)
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core import mail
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
from app.core.rate_limit import (
    ACCESS_REQUEST_LIMIT,
    AUTH_LIMIT,
    LOGIN_LIMIT,
    PASSWORD_RESET_LIMIT,
    _get_client_ip,
    limiter,
)
from app.core.tokens import (
    InvalidToken,
    TokenType,
    access_ttl,
    decode_token,
    issue_access_token,
    refresh_ttl,
)
from app.db.database import get_db
from app.models.domain import TargetType, User
from app.schemas.access_requests import (
    AcceptInviteRequest,
    AccessRequestReceived,
    AccessRequestSubmit,
    InvitePreview,
)
from app.schemas.auth import DemoAvailability, Principal
from app.schemas.auth_credentials import LoginRequest
from app.schemas.password_reset import (
    ForgotPasswordReceived,
    ForgotPasswordRequest,
    PasswordResetPreview,
    PasswordResetRequest,
)
from app.services.access_requests import (
    InvalidInviteError,
    resolve_invite,
    redeem_invite,
    submit_access_request,
)
from app.services.audit_context import AuditContext
from app.services.identity_audit import record_invite_accepted, record_password_reset
from app.services.password_reset import (
    InvalidPasswordResetError,
    issue_password_reset,
    resolve_password_reset,
    redeem_password_reset,
)
from app.services.scientific_catalog import workspace_has_stale_catalogue
from app.services.sessions import (
    REASON_DEMO_UNSAFE,
    REASON_LOGOUT,
    REASON_PASSWORD_CHANGED,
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


def _cookies_require_https() -> bool:
    """Return whether session cookies must carry the ``Secure`` attribute."""
    return os.getenv("ENV", "production") != "development"


def _set_session_cookies(
    response: Response, user_id: UUID, refresh_token: str, *, session_id: UUID
) -> None:
    """Issue a fresh access token and attach it and ``refresh_token`` as httpOnly cookies.

    The refresh token comes from the session service: it must carry the ``jti`` its
    ``user_sessions`` row records as current, or the next refresh is treated as a replay.
    """
    secure = _cookies_require_https()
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

    Dead cookies left in place turn one expired session into a redirect loop.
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
        HTTPException: 503 when ``AUTH_MODE`` is not ``jwt``.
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


def _with_catalogue_stale(db: Session, principal: Principal) -> Principal:
    """Attach the active workspace's catalogue signal to browser identity responses."""
    workspace = principal.active_workspace
    stale = workspace is not None and workspace_has_stale_catalogue(db, workspace.id)
    return principal.model_copy(update={"catalogue_stale": stale})


@router.get("/auth/me", response_model=Principal)
@limiter.limit(AUTH_LIMIT)
def get_current_principal(
    request: Request,
    current_principal: Principal = Depends(get_principal_context),
    db: Session = Depends(get_db),
) -> Principal:
    """Return the resolved principal for the current request."""
    return _with_catalogue_stale(db, current_principal)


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
    _require_session_mode()
    user = _find_user_by_email(db, credentials.email)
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
    _set_session_cookies(response, user.id, refresh_token, session_id=session.id)
    logger.info("Signed in user %s (session %s)", user.id, session.id)
    return _with_catalogue_stale(db, resolve_workspace_context(db, principal, None))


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
    _clear_session_cookies(response)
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
    _require_session_mode()
    raw_token = request.cookies.get(JWT_REFRESH_COOKIE)
    if not raw_token:
        logger.warning("Refresh refused: the request carried no refresh cookie")
        return _refused_refresh()

    try:
        claims = decode_token(raw_token, TokenType.REFRESH)
    except InvalidToken as exc:
        logger.warning("Refresh refused: unusable refresh token (%s)", exc)
        return _refused_refresh()

    try:
        refresh_token = rotate_session(db, claims, max_age=_session_cap(db, claims.subject))
        # Committed before the user lookup below can fail: a detected reuse must stay
        # revoked and a rotation must stay rotated.
        db.commit()
    except SessionError as exc:
        db.commit()
        logger.warning("Refresh refused for user %s: %s", claims.subject, exc)
        return _refused_refresh()
    except DemoAccountUnsafeError as exc:
        db.rollback()
        revoke_all_sessions_for_user(db, claims.subject, reason=REASON_DEMO_UNSAFE)
        db.commit()
        logger.warning("Refresh refused for demo user %s: %s", claims.subject, exc)
        return _refused_refresh()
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
        return _refused_refresh()
    if user is None:
        logger.warning("Refresh refused: token names unknown user %s", claims.subject)
        return _refused_refresh()

    principal = _resolve_user_principal(db, user)
    assert claims.session_id is not None
    _set_session_cookies(response, user.id, refresh_token, session_id=claims.session_id)
    return _with_catalogue_stale(db, resolve_workspace_context(db, principal, None))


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
    _require_session_mode()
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
    _set_session_cookies(response, user.id, refresh_token, session_id=session.id)
    logger.info(
        "Started demo session %s from %s", session.id, _get_client_ip(request)
    )
    return _with_catalogue_stale(db, resolve_workspace_context(db, principal, None))


@router.post(
    "/auth/request-access",
    response_model=AccessRequestReceived,
    status_code=status.HTTP_202_ACCEPTED,
)
@limiter.limit(ACCESS_REQUEST_LIMIT)
def request_access(
    request: Request,
    payload: AccessRequestSubmit,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> AccessRequestReceived:
    """Record a sign-up request and tell an administrator about it.

    Answers ``202 received`` for every well-formed body, including an address that
    already has a request or an account, so the form cannot enumerate accounts.

    Raises:
        HTTPException: 503 if the identity store cannot be written.
    """
    try:
        access_request = submit_access_request(
            db,
            email=payload.email,
            display_name=payload.display_name,
            organization=payload.organization,
            reason=payload.reason,
        )
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        logger.exception("Failed to record an access request")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=AUTH_SERVICE_UNAVAILABLE_DETAIL,
        ) from None

    if access_request is not None:
        # Rendered now, with plain values: the task runs after this session is closed and
        # must not read the ORM row then.
        subject, text = mail.access_request_notification(
            display_name=access_request.display_name,
            email=access_request.email,
            organization=access_request.organization,
            reason=access_request.reason,
            requested_at=access_request.created_at,
        )
        background_tasks.add_task(
            mail.send_email,
            to=mail.access_request_notify_to(),
            subject=subject,
            text=text,
            target_type=TargetType.ACCESS_REQUEST,
            target_id=str(access_request.id),
        )
        logger.info(
            "Recorded access request %s from %s", access_request.id, _get_client_ip(request)
        )
    return AccessRequestReceived()


@router.get("/auth/invite", response_model=InvitePreview)
@limiter.limit(AUTH_LIMIT)
def preview_invite(
    request: Request,
    token: str = Query(..., min_length=1, max_length=4096),
    db: Session = Depends(get_db),
) -> InvitePreview:
    """Say who an invite is for, so the password form can show it before asking.

    Raises:
        HTTPException: 400 ``invalid_invite`` — identically for an expired,
            tampered, already-used, or unknown-account token.
    """
    _require_session_mode()
    try:
        user = resolve_invite(db, token)
    except InvalidInviteError as exc:
        logger.info("Invite preview refused from %s (%s)", _get_client_ip(request), exc)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=INVALID_INVITE_DETAIL,
        ) from None
    return InvitePreview(email=user.email, display_name=user.display_name)


@router.post(
    "/auth/accept-invite",
    response_model=Principal,
)
@limiter.limit(LOGIN_LIMIT)
def accept_invite(
    request: Request,
    response: Response,
    payload: AcceptInviteRequest,
    db: Session = Depends(get_db),
) -> Principal:
    """Set the password an invite allows and start a session with it.

    Raises:
        HTTPException: 400 ``invalid_invite`` for a token the account can no
            longer honour; 422 ``password_policy`` when the chosen password is
            below the floor; 503 when session sign-in is not configured.
    """
    _require_session_mode()
    try:
        user = redeem_invite(db, payload.token)
    except InvalidInviteError as exc:
        logger.warning("Invite refused from %s (%s)", _get_client_ip(request), exc)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=INVALID_INVITE_DETAIL,
        ) from None
    try:
        user.password_hash = hash_password(payload.password)
    except PasswordPolicyError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "password_policy", "message": str(exc)},
        ) from None
    record_invite_accepted(db, AuditContext.from_request(request, user), user)
    # A new password ends every session opened under the old one, including one a leaked
    # earlier invite token started.
    revoke_all_sessions_for_user(db, user.id, reason=REASON_PASSWORD_CHANGED)
    session, refresh_token = start_session(db, user, request=request)
    db.commit()

    principal = _resolve_user_principal(db, user)
    _set_session_cookies(response, user.id, refresh_token, session_id=session.id)
    logger.info("Accepted invite and signed in user %s (session %s)", user.id, session.id)
    return _with_catalogue_stale(db, resolve_workspace_context(db, principal, None))


@router.post(
    "/auth/forgot-password",
    response_model=ForgotPasswordReceived,
    status_code=status.HTTP_202_ACCEPTED,
)
@limiter.limit(PASSWORD_RESET_LIMIT)
def forgot_password(
    request: Request,
    payload: ForgotPasswordRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> ForgotPasswordReceived:
    """Mail a one-hour, single-use reset link to an account, if there is one.

    Answers ``202 received`` for every well-formed address, known or not, so the form
    cannot enumerate accounts.

    Raises:
        HTTPException: 503 when session sign-in is not configured, or when the identity
            store cannot be read.
    """
    _require_session_mode()
    user = _find_user_by_email(db, payload.email)
    if user is None or not user.is_active or is_demo_address(user.email):
        logger.info(
            "Password reset requested from %s for %s (account_found=%s, active=%s, demo=%s); "
            "nothing sent",
            _get_client_ip(request),
            user.id if user is not None else payload.email,
            user is not None,
            user.is_active if user is not None else None,
            user is not None and is_demo_address(user.email),
        )
        return ForgotPasswordReceived()

    reset = issue_password_reset(user)
    # Rendered now, with plain values: the task runs after this session is closed and
    # must not read the ORM row then.
    subject, text = mail.password_reset_message(
        display_name=user.display_name,
        reset_url=mail.reset_url_for(reset.token),
        expires_at=reset.expires_at,
    )
    background_tasks.add_task(
        mail.send_email,
        to=user.email,
        subject=subject,
        text=text,
        target_type=TargetType.USER,
        target_id=str(user.id),
    )
    logger.info(
        "Password reset link issued for user %s from %s", user.id, _get_client_ip(request)
    )
    return ForgotPasswordReceived()


@router.get("/auth/password-reset", response_model=PasswordResetPreview)
@limiter.limit(AUTH_LIMIT)
def preview_password_reset(
    request: Request,
    token: str = Query(..., min_length=1, max_length=4096),
    db: Session = Depends(get_db),
) -> PasswordResetPreview:
    """Say who a reset link is for, so the password form can show it before asking.

    Raises:
        HTTPException: 400 ``invalid_password_reset`` — identically for an
            expired, tampered, already-used, or unknown-account token.
    """
    _require_session_mode()
    try:
        user = resolve_password_reset(db, token)
    except InvalidPasswordResetError as exc:
        logger.info("Reset preview refused from %s (%s)", _get_client_ip(request), exc)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=INVALID_PASSWORD_RESET_DETAIL,
        ) from None
    return PasswordResetPreview(email=user.email, display_name=user.display_name)


@router.post(
    "/auth/password-reset",
    response_model=Principal,
)
@limiter.limit(LOGIN_LIMIT)
def reset_password(
    request: Request,
    response: Response,
    payload: PasswordResetRequest,
    db: Session = Depends(get_db),
) -> Principal:
    """Replace the password a reset link allows and start a session with it.

    Setting the password retires the link: the token is bound to the old hash.

    Raises:
        HTTPException: 400 ``invalid_password_reset`` for a token the account can no
            longer honour; 422 ``password_policy`` when the chosen password is below the
            floor; 503 when session sign-in is not configured.
    """
    _require_session_mode()
    try:
        user = redeem_password_reset(db, payload.token)
    except InvalidPasswordResetError as exc:
        logger.warning("Password reset refused from %s (%s)", _get_client_ip(request), exc)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=INVALID_PASSWORD_RESET_DETAIL,
        ) from None
    try:
        user.password_hash = hash_password(payload.password)
    except PasswordPolicyError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "password_policy", "message": str(exc)},
        ) from None
    record_password_reset(db, AuditContext.from_request(request, user), user)
    # A reset ends every session opened under the old password.
    revoke_all_sessions_for_user(db, user.id, reason=REASON_PASSWORD_CHANGED)
    session, refresh_token = start_session(db, user, request=request)
    db.commit()

    principal = _resolve_user_principal(db, user)
    _set_session_cookies(response, user.id, refresh_token, session_id=session.id)
    logger.info("Reset the password and signed in user %s (session %s)", user.id, session.id)
    return _with_catalogue_stale(db, resolve_workspace_context(db, principal, None))
