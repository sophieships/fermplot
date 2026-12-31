"""Public account recovery endpoints: access requests, invites and password resets."""

from __future__ import annotations

import logging
from collections.abc import Callable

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
from sqlalchemy.orm import Session

from app.api.refusals import TEXT, coded_validation_responses
from app.api.session_cookies import (
    INVALID_INVITE_DETAIL,
    INVALID_PASSWORD_RESET_DETAIL,
    SESSION_MODE_RESPONSES,
    SignedIn,
    find_user_by_email,
    password_allowed,
    publish_session,
    require_session_mode,
    signed_in,
)
from app.core import mail
from app.core.demo_access import is_demo_address
from app.core.passwords import PasswordPolicyError, hash_password
from app.core.rate_limit import (
    ACCESS_REQUEST_LIMIT,
    AUTH_LIMIT,
    LOGIN_LIMIT,
    PASSWORD_RESET_LIMIT,
    limiter,
)
from app.db.database import get_db
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import SessionRevocationReason, TargetType, User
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
    redeem_invite,
    resolve_invite,
    submit_access_request,
)
from app.services.audit_context import AuditContext
from app.services.global_commands import run_global_command
from app.services.identity_audit import record_invite_accepted, record_password_reset
from app.services.password_reset import (
    InvalidPasswordResetError,
    redeem_password_reset,
    reissue_password_reset,
    resolve_password_reset,
)
from app.services.sessions import (
    revoke_all_sessions_for_user,
    start_session,
)
from app.services.users import retire_links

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
        AuthServiceBusy: 503 ``auth_service_busy`` when the store stayed locked too long.
    """

    def record(_deadline: float) -> tuple[str, tuple[str, str]] | None:
        access_request = submit_access_request(
            db,
            email=payload.email,
            display_name=payload.display_name,
            organization=payload.organization,
            reason=payload.reason,
        )
        if access_request is None:
            return None
        notification = mail.access_request_notification(
            display_name=access_request.display_name,
            email=access_request.email,
            organization=access_request.organization,
            reason=access_request.reason,
            requested_at=access_request.created_at,
        )
        return str(access_request.id), notification

    recorded = run_global_command(db, "credential", handler=record, identity_errors=True)
    if recorded is not None:
        request_id, (subject, text) = recorded
        background_tasks.add_task(
            mail.send_email,
            to=mail.access_request_notify_to(),
            subject=subject,
            text=text,
            target_type=TargetType.ACCESS_REQUEST,
            target_id=request_id,
        )
        logger.info("Recorded access request %s", request_id)
    return AccessRequestReceived()


def _replace_password(
    db: Session,
    request: Request,
    user: User,
    password: str,
    record: Callable[[Session, AuditContext, User], None],
) -> SignedIn:
    """Stage a new password, end every older session and open one under the new password.

    Raises:
        Refusal: 422 ``password_policy`` when the password is below the floor.
    """
    try:
        user.password_hash = hash_password(password)
    except PasswordPolicyError as exc:
        raise Refusal(RefusalKind.INVALID, "password_policy", message=str(exc)) from None
    # A new password ends every session opened under the old one, including one a leaked
    # earlier link started.
    retire_links(db, user)
    revoke_all_sessions_for_user(db, user.id, reason=SessionRevocationReason.PASSWORD_CHANGED)
    session, refresh_token = start_session(db, user, request=request)
    replaced = signed_in(db, user, session.id, refresh_token)
    record(db, AuditContext.from_request(request, user), user)
    return replaced


@router.get("/auth/invite", response_model=InvitePreview, responses=SESSION_MODE_RESPONSES)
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
        logger.info("Invite preview refused (%s)", exc)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=INVALID_INVITE_DETAIL,
        ) from None
    return InvitePreview(email=user.email, display_name=user.display_name)


@router.post(
    "/auth/accept-invite",
    response_model=Principal,
    responses={
        **SESSION_MODE_RESPONSES,
        **coded_validation_responses("password_policy", message=TEXT),
    },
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
            longer honor; 503 when session sign-in is not configured or the identity store fails.
        Refusal: 422 ``password_policy`` when the chosen password is below the floor.
        AuthServiceBusy: 503 ``auth_service_busy`` when the account stayed locked too long.
    """
    require_session_mode()

    def accept(_deadline: float) -> SignedIn:
        try:
            user = redeem_invite(db, payload.token)
        except InvalidInviteError as exc:
            logger.warning("Invite refused (%s)", exc)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=INVALID_INVITE_DETAIL,
            ) from None
        return _replace_password(db, request, user, payload.password, record_invite_accepted)

    session = run_global_command(db, "credential", handler=accept, identity_errors=True)
    logger.info(
        "Accepted invite and signed in user %s (session %s)", session.user_id, session.session_id
    )
    return publish_session(response, session)


@router.post(
    "/auth/forgot-password",
    response_model=ForgotPasswordReceived,
    status_code=status.HTTP_202_ACCEPTED,
    responses=SESSION_MODE_RESPONSES,
)
@limiter.limit(PASSWORD_RESET_LIMIT)
def forgot_password(
    request: Request,
    payload: ForgotPasswordRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> ForgotPasswordReceived:
    """Mail a one-hour, single-use reset link to an account, if there is one.

    The new link retires every earlier reset link of the account, never an invite. Answers
    ``202 received`` for every well-formed address, known or not, so the form cannot
    enumerate accounts.

    Raises:
        HTTPException: 503 when session sign-in is not configured, or when the identity
            store cannot be read or written.
        AuthServiceBusy: 503 ``auth_service_busy`` when the account stayed locked too long.
    """
    require_session_mode()
    user = find_user_by_email(db, payload.email)
    if (
        user is None
        or not user.is_active
        or is_demo_address(user.email)
        or not password_allowed(db, user)
    ):
        logger.info(
            "Password reset requested (account_found=%s, active=%s, demo=%s); nothing sent",
            user is not None,
            user.is_active if user is not None else None,
            user is not None and is_demo_address(user.email),
        )
        return ForgotPasswordReceived()
    user_id, address = user.id, user.email

    def issue(_deadline: float) -> tuple[str, str] | None:
        reset = reissue_password_reset(db, user)
        if reset is None:
            return None
        # Rendered now, with plain values: the task runs after this session is closed and
        # must not read the ORM row then.
        return mail.password_reset_message(
            display_name=user.display_name,
            reset_url=mail.reset_url_for(reset.token),
            expires_at=reset.expires_at,
        )

    message = run_global_command(db, "credential", handler=issue, identity_errors=True)
    if message is None:
        logger.info("Password reset for user %s deactivated meanwhile; nothing sent", user_id)
        return ForgotPasswordReceived()
    subject, text = message
    background_tasks.add_task(
        mail.send_email,
        to=address,
        subject=subject,
        text=text,
        target_type=TargetType.USER,
        target_id=str(user_id),
    )
    logger.info("Password reset link issued for user %s", user_id)
    return ForgotPasswordReceived()


@router.get(
    "/auth/password-reset",
    response_model=PasswordResetPreview,
    responses=SESSION_MODE_RESPONSES,
)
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
        if not password_allowed(db, user):
            raise InvalidPasswordResetError
    except InvalidPasswordResetError as exc:
        logger.info("Reset preview refused (%s)", exc)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=INVALID_PASSWORD_RESET_DETAIL,
        ) from None
    return PasswordResetPreview(email=user.email, display_name=user.display_name)


@router.post(
    "/auth/password-reset",
    response_model=Principal,
    responses={
        **SESSION_MODE_RESPONSES,
        **coded_validation_responses("password_policy", message=TEXT),
    },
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
            longer honor; 503 when session sign-in is not configured or the identity store fails.
        Refusal: 422 ``password_policy`` when the chosen password is below the floor.
        AuthServiceBusy: 503 ``auth_service_busy`` when the account stayed locked too long.
    """
    require_session_mode()

    def reset(_deadline: float) -> SignedIn:
        try:
            user = redeem_password_reset(db, payload.token)
            if not password_allowed(db, user):
                raise InvalidPasswordResetError
        except InvalidPasswordResetError as exc:
            logger.warning("Password reset refused (%s)", exc)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=INVALID_PASSWORD_RESET_DETAIL,
            ) from None
        return _replace_password(db, request, user, payload.password, record_password_reset)

    session = run_global_command(db, "credential", handler=reset, identity_errors=True)
    logger.info(
        "Reset the password and signed in user %s (session %s)",
        session.user_id,
        session.session_id,
    )
    return publish_session(response, session)
