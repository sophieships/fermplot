"""Authentication endpoints: principal introspection and session sign-in."""

from __future__ import annotations

import logging
import os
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
from app.models.domain import User
from app.schemas.access_requests import (
    AcceptInviteRequest,
    AccessRequestReceived,
    AccessRequestSubmit,
    InvitePreview,
)
from app.schemas.auth import Principal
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
    submit_access_request,
)
from app.services.audit_context import AuditContext
from app.services.identity_audit import record_invite_accepted, record_password_reset
from app.services.password_reset import (
    InvalidPasswordResetError,
    issue_password_reset,
    resolve_password_reset,
)
from app.services.sessions import (
    REASON_LOGOUT,
    REASON_PASSWORD_CHANGED,
    SessionError,
    revoke_all_sessions_for_user,
    revoke_session,
    rotate_session,
    session_from_refresh_cookie,
    start_session,
)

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
INVALID_INVITE_DETAIL = {"code": "invalid_invite"}
INVALID_PASSWORD_RESET_DETAIL = {"code": "invalid_password_reset"}


def _cookies_require_https() -> bool:
    """Return whether session cookies must carry the ``Secure`` attribute."""
    return os.getenv("ENV", "production") != "development"


def _set_session_cookies(response: Response, user_id: UUID, refresh_token: str) -> None:
    """Issue a fresh access token and attach it and ``refresh_token`` as httpOnly cookies.

    The refresh token is minted by the session service, not here: it has to
    carry the ``jti`` its ``user_sessions`` row records as current, or the next
    refresh would read as a replay.
    """
    secure = _cookies_require_https()
    response.set_cookie(
        JWT_ACCESS_COOKIE,
        issue_access_token(user_id),
        # The cookie deliberately outlives the token it carries. The frontend
        # middleware decides "is there a session here" from this cookie's
        # presence alone (frontend/src/middleware.ts) and cannot see the
        # refresh cookie, which is path-scoped to /api/auth below. Expiring
        # this one with its token therefore deleted the only evidence a
        # signed-in visitor had, and every client-side navigation made after
        # the access token lapsed was redirected to /login even though one
        # refresh would have repaired the session silently.
        #
        # Nothing about the credential got longer-lived: the JWT inside still
        # expires after access_ttl(), a request presenting a lapsed one still
        # gets the 401 that drives the client's refresh-once-and-retry, and
        # sign-out and a refused refresh still clear both cookies.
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
    try:
        session, refresh_token = start_session(db, user, request=request)
        db.commit()
    except SQLAlchemyError:
        # A refresh token whose family was never written would be refused on
        # its first refresh; say so now rather than hand out cookies that die
        # in fifteen minutes.
        db.rollback()
        logger.exception("Failed to persist a session for user %s", user.id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=AUTH_SERVICE_UNAVAILABLE_DETAIL,
        ) from None
    _set_session_cookies(response, user.id, refresh_token)
    logger.info("Signed in user %s (session %s)", user.id, session.id)
    return resolve_workspace_context(db, principal, None)


@router.post(
    "/auth/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
@limiter.limit(AUTH_LIMIT)
async def logout(request: Request, db: Session = Depends(get_db)) -> Response:
    """Clear both session cookies and revoke the refresh-token family behind them.

    Succeeds whether or not the caller held a session, and in every
    ``AUTH_MODE``: signing out must be idempotent, and reporting that there was
    nothing to clear would tell an unauthenticated caller something it has no
    business learning. The revoke is best effort for the same reason — a dead
    or missing refresh cookie simply has no family to close.

    What this does and does not revoke: the refresh token's family is closed,
    so no copy of it can be renewed again. A copy of the *access* token already
    taken stays valid for its short TTL (15 minutes by default) — access tokens
    are deliberately stateless. To cut an account off at once, deactivate it:
    principal resolution re-reads ``is_active`` on every request.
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
            # The cookies are cleared either way; a store that cannot be written
            # must not turn a sign-out into an error the person has to retry.
            db.rollback()
            logger.exception("Failed to revoke session %s on logout", claims.session_id)
    return response


@router.post(
    "/auth/refresh",
    response_model=Principal,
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

    Rotation is checked against the persisted ``user_sessions`` family (GitHub
    issue #510): only the family's *current* refresh token is honoured. A
    token that was rotated away and is presented again is a replay — the thief
    or the victim holds a copy — and the whole family is revoked, so the holder
    of the current token is signed out as well. Every refusal is the same
    opaque 401; the operator log says which it was.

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
        refresh_token = rotate_session(db, claims)
        # Committed now, before the user lookup below can fail: a detected
        # reuse must stay revoked, and a rotation must stay rotated, whatever
        # else this request goes on to do.
        db.commit()
    except SessionError as exc:
        db.commit()
        logger.warning("Refresh refused for user %s: %s", claims.subject, exc)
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
    _set_session_cookies(response, user.id, refresh_token)
    return resolve_workspace_context(db, principal, None)


@router.post(
    "/auth/request-access",
    response_model=AccessRequestReceived,
    status_code=status.HTTP_202_ACCEPTED,
)
@limiter.limit(ACCESS_REQUEST_LIMIT)
async def request_access(
    request: Request,
    payload: AccessRequestSubmit,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> AccessRequestReceived:
    """Record a sign-up request and tell an administrator about it.

    Answers ``202 received`` for every well-formed body — when a request was
    recorded, when the address already has a pending one, and when it already
    has an account — so the form cannot be used to learn which addresses are
    known. The notification goes out after the response and its failure is
    logged, never surfaced: the row is the record, the mail is a courtesy.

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
        # Rendered now, with plain values: the task runs after this session is
        # closed and must not read the ORM row then.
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
        )
        logger.info(
            "Recorded access request %s from %s", access_request.id, _get_client_ip(request)
        )
    return AccessRequestReceived()


@router.get("/auth/invite", response_model=InvitePreview)
@limiter.limit(AUTH_LIMIT)
async def preview_invite(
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
async def accept_invite(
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
        user = resolve_invite(db, payload.token)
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
    # The actor is the account itself: nobody else can know this password.
    record_invite_accepted(db, AuditContext.from_request(request, user), user)
    # A new password ends every session that was opened under the old one —
    # including, for an invite, any session a leaked earlier token started.
    revoke_all_sessions_for_user(db, user.id, reason=REASON_PASSWORD_CHANGED)
    session, refresh_token = start_session(db, user, request=request)
    db.commit()

    principal = _resolve_user_principal(db, user)
    _set_session_cookies(response, user.id, refresh_token)
    logger.info("Accepted invite and signed in user %s (session %s)", user.id, session.id)
    return resolve_workspace_context(db, principal, None)


@router.post(
    "/auth/forgot-password",
    response_model=ForgotPasswordReceived,
    status_code=status.HTTP_202_ACCEPTED,
)
@limiter.limit(PASSWORD_RESET_LIMIT)
async def forgot_password(
    request: Request,
    payload: ForgotPasswordRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> ForgotPasswordReceived:
    """Mail a one-hour, single-use reset link to an account, if there is one.

    Answers ``202 received`` for every well-formed address — known, unknown,
    or deactivated — so the form cannot be used to learn which addresses hold
    an account. The mail goes out after the response and its failure is
    logged, never surfaced: the person is told the same thing either way and
    can simply ask again.

    Raises:
        HTTPException: 503 when session sign-in is not configured, or when the
            identity store cannot be read.
    """
    _require_session_mode()
    user = _find_user_by_email(db, payload.email)
    if user is None or not user.is_active:
        # The address is echoed only when no account matched, the one case
        # where an operator needs to see what was typed; a deactivated account
        # is named by ID, like a refused sign-in.
        logger.info(
            "Password reset requested from %s for %s (account_found=%s, active=%s); nothing sent",
            _get_client_ip(request),
            user.id if user is not None else payload.email,
            user is not None,
            user.is_active if user is not None else None,
        )
        return ForgotPasswordReceived()

    reset = issue_password_reset(user)
    # Rendered now, with plain values: the task runs after this session is
    # closed and must not read the ORM row then.
    subject, text = mail.password_reset_message(
        display_name=user.display_name,
        reset_url=mail.reset_url_for(reset.token),
        expires_at=reset.expires_at,
    )
    background_tasks.add_task(mail.send_email, to=user.email, subject=subject, text=text)
    logger.info(
        "Password reset link issued for user %s from %s", user.id, _get_client_ip(request)
    )
    return ForgotPasswordReceived()


@router.get("/auth/password-reset", response_model=PasswordResetPreview)
@limiter.limit(AUTH_LIMIT)
async def preview_password_reset(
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
async def reset_password(
    request: Request,
    response: Response,
    payload: PasswordResetRequest,
    db: Session = Depends(get_db),
) -> Principal:
    """Replace the password a reset link allows and start a session with it.

    Setting the password is what retires the link: the token was bound to the
    old hash, so the same URL cannot be used a second time.

    Raises:
        HTTPException: 400 ``invalid_password_reset`` for a token the account
            can no longer honour; 422 ``password_policy`` when the chosen
            password is below the floor; 503 when session sign-in is not
            configured.
    """
    _require_session_mode()
    try:
        user = resolve_password_reset(db, payload.token)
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
    # The actor is the account itself: only the holder of the mailbox got here.
    record_password_reset(db, AuditContext.from_request(request, user), user)
    # A reset is the moment the account's holder says "someone else may hold
    # my credential": every session under the old password ends here.
    revoke_all_sessions_for_user(db, user.id, reason=REASON_PASSWORD_CHANGED)
    session, refresh_token = start_session(db, user, request=request)
    db.commit()

    principal = _resolve_user_principal(db, user)
    _set_session_cookies(response, user.id, refresh_token)
    logger.info("Reset the password and signed in user %s (session %s)", user.id, session.id)
    return resolve_workspace_context(db, principal, None)
