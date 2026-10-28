"""Public account recovery endpoints: access requests, invites and password resets."""

from __future__ import annotations

import logging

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
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.session_cookies import (
    INVALID_INVITE_DETAIL,
    INVALID_PASSWORD_RESET_DETAIL,
    find_user_by_email,
    require_session_mode,
    set_session_cookies,
)
from app.core import mail
from app.core.identity_reads import AUTH_SERVICE_UNAVAILABLE_DETAIL
from app.core.auth import (
    _resolve_user_principal,
    resolve_workspace_context,
)
from app.core.demo_access import is_demo_address
from app.core.passwords import PasswordPolicyError, hash_password
from app.core.rate_limit import (
    ACCESS_REQUEST_LIMIT,
    AUTH_LIMIT,
    LOGIN_LIMIT,
    PASSWORD_RESET_LIMIT,
    _get_client_ip,
    limiter,
)
from app.db.database import get_db
from app.models.domain import TargetType
from app.schemas.access_requests import (
    AcceptInviteRequest,
    AccessRequestReceived,
    AccessRequestSubmit,
    InvitePreview,
)
from app.schemas.auth import Principal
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
from app.services.sessions import (
    REASON_PASSWORD_CHANGED,
    revoke_all_sessions_for_user,
    start_session,
)

logger = logging.getLogger(__name__)

router = APIRouter()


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
    require_session_mode()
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
    require_session_mode()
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
    set_session_cookies(response, user.id, refresh_token, session_id=session.id)
    logger.info("Accepted invite and signed in user %s (session %s)", user.id, session.id)
    return resolve_workspace_context(db, principal, None)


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
    require_session_mode()
    user = find_user_by_email(db, payload.email)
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
    require_session_mode()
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
    require_session_mode()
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
    set_session_cookies(response, user.id, refresh_token, session_id=session.id)
    logger.info("Reset the password and signed in user %s (session %s)", user.id, session.id)
    return resolve_workspace_context(db, principal, None)
