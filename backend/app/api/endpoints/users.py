"""Platform-admin endpoints for accounts, passwords, and workspace membership."""

from __future__ import annotations

import logging
from collections.abc import Callable, Generator
from contextlib import contextmanager
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.invites import InviteEmail, invite_email, invite_response
from app.api.refusals import UNKNOWN_ROLE, coded_refusal, refusal_responses, validation_responses
from app.api.session_cookies import password_allowed
from app.auth import require_platform_admin
from app.core.demo_access import is_demo_address
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.kernel.refusals import Refusal, RefusalKind
from app.kernel.wire import NO_STORE
from app.models.domain import CredentialRevocationReason, SessionRevocationReason, User
from app.schemas.access_requests import InviteIssued
from app.schemas.auth import Principal
from app.schemas.delegated_credentials import DelegatedCredentialSummary
from app.schemas.users import (
    MembershipAssignRequest,
    UserCreateRequest,
    UserListResponse,
    UserMembershipRead,
    UserRead,
    UserUpdateRequest,
)
from app.services.access_requests import reissue_invite
from app.services.audit_context import AuditContext
from app.services.delegated_credentials import (
    revoke_credential,
    revoke_ended_credentials,
    summarize,
)
from app.services.global_commands import run_global_command
from app.services.identity_audit import (
    record_invite_issued,
    record_membership_changed,
    record_user_created,
    record_user_updated,
    user_snapshot,
)
from app.services.sessions import (
    revoke_all_sessions_for_user,
)
from app.services.users import (
    DuplicateEmailError,
    LastPlatformAdminError,
    MembershipNotFoundError,
    UnknownRoleError,
    UserNotFoundError,
    UserProfile,
    UserServiceError,
    WorkspaceNotFoundError,
    assign_recorded_membership,
    create_user,
    list_user_profiles,
    load_user_profile,
    lock_existing_user,
    lock_identity_writes,
    revoke_membership,
    update_user,
)

logger = logging.getLogger(__name__)

router = APIRouter(dependencies=[Depends(require_platform_admin)])

_REFUSALS: dict[type[UserServiceError], tuple[int, str]] = {
    DuplicateEmailError: (status.HTTP_409_CONFLICT, "email_already_exists"),
    UserNotFoundError: (status.HTTP_404_NOT_FOUND, "user_not_found"),
    LastPlatformAdminError: (status.HTTP_409_CONFLICT, "last_platform_admin"),
    WorkspaceNotFoundError: (status.HTTP_404_NOT_FOUND, "workspace_not_found"),
    MembershipNotFoundError: (status.HTTP_404_NOT_FOUND, "membership_not_found"),
}


def _missing(description: str, *codes: str) -> dict[int | str, dict[str, object]]:
    return refusal_responses(404, description, *(coded_refusal(code) for code in codes))


_USER_MISSING = _missing("No such account", "user_not_found")


@contextmanager
def user_admin_errors() -> Generator[None]:
    """Translate a users write's domain refusals after the command rolled back."""
    try:
        yield
    except UnknownRoleError as exc:
        raise Refusal(RefusalKind.INVALID, "unknown_role", message=str(exc)) from None
    except tuple(_REFUSALS) as exc:
        status_code, code = _REFUSALS[type(exc)]
        detail = {"code": code}
        if isinstance(exc, LastPlatformAdminError):
            detail["message"] = str(exc)
        raise HTTPException(status_code=status_code, detail=detail) from None


def _run_identity_command[ResultT](
    db: Session, principal: Principal, stage: Callable[[float], ResultT], *, operation: str
) -> ResultT:
    return run_global_command(
        db,
        principal,
        audit_operation=operation,
        handler=stage,
        serializer=lambda: lock_identity_writes(db),
        errors=user_admin_errors(),
    )


def _refuse_demo_account(email: str | None) -> None:
    if is_demo_address(email):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"code": "demo_account"})


def _serialize(profile: UserProfile) -> UserRead:
    """Render one resolved profile, never touching the stored password hash."""
    return UserRead(
        id=profile.user.id,
        email=profile.user.email,
        display_name=profile.user.display_name,
        is_active=bool(profile.user.is_active),
        platform_roles=profile.platform_roles,
        memberships=[
            UserMembershipRead(
                workspace_id=membership.workspace.id,
                workspace_slug=membership.workspace.slug,
                workspace_name=membership.workspace.name,
                role=membership.role_name,
                is_active=membership.is_active,
            )
            for membership in profile.memberships
        ],
    )


def _read(db: Session, user: User) -> UserRead:
    return _serialize(load_user_profile(db, user))


@router.get("/users", response_model=UserListResponse)
@limiter.limit(DATA_LIMIT)
def list_users(
    request: Request,
    db: Session = Depends(get_db),
) -> UserListResponse:
    """List every account with its platform roles and workspace memberships."""
    users = [_serialize(profile) for profile in list_user_profiles(db)]
    return UserListResponse(users=users, total=len(users))


@router.post(
    "/users",
    response_model=UserRead,
    status_code=status.HTTP_201_CREATED,
    responses=validation_responses(UNKNOWN_ROLE),
)
@limiter.limit(WRITE_LIMIT)
def create_user_account(
    request: Request,
    payload: UserCreateRequest,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_platform_admin),
) -> UserRead:
    """Create an account with a password and its platform role grants.

    Raises:
        HTTPException: 401 ``credential_revoked`` or 403 ``platform_admin_required``
            when live authority is gone; 409 ``email_already_exists`` when the address
            is taken.
        Refusal: 422 ``unknown_role`` when a requested role has no vocabulary row.
        CommandBusyError: A lock wait or the command budget ran out.
    """
    ctx = AuditContext.from_request(request, principal)

    def stage(deadline: float) -> UserRead:
        user = create_user(
            db,
            email=payload.email,
            display_name=payload.display_name,
            password=payload.password,
            platform_roles=payload.platform_roles,
        )
        record_user_created(
            db,
            ctx,
            user,
            platform_roles=list(payload.platform_roles),
            via="admin_create",
            strict=True,
        )
        return _read(db, user)

    created = _run_identity_command(db, principal, stage, operation="user.create")
    logger.info("Created user %s", created.id)
    return created


@router.patch("/users/{user_id}", response_model=UserRead, responses=_USER_MISSING)
@limiter.limit(WRITE_LIMIT)
def update_user_account(
    request: Request,
    user_id: UUID,
    payload: UserUpdateRequest,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_platform_admin),
) -> UserRead:
    """Rename an account, activate or deactivate it, or set its password.

    Raises:
        HTTPException: 401 ``credential_revoked`` or 403 ``platform_admin_required``
            when live authority is gone; 404 ``user_not_found``; 409
            ``last_platform_admin`` if deactivation would remove the last active
            administrator with a password, or ``demo_account`` for a password on the
            demo account.
        CommandBusyError: A lock wait or the command budget ran out.
    """
    ctx = AuditContext.from_request(request, principal)

    def stage(deadline: float) -> UserRead:
        if payload.password is not None:
            # Unlocked read: update_user locks the admin role before the user row.
            _refuse_demo_account(db.scalar(select(User.email).where(User.id == user_id)))
        update = update_user(
            db,
            user_id,
            display_name=payload.display_name,
            is_active=payload.is_active,
            password=payload.password,
        )
        user = update.user
        if payload.password is not None or user_snapshot(user) != update.before:
            record_user_updated(db, ctx, user, before=update.before, strict=True)
        # A new password must not leave an old session renewable, and a deactivated account's
        # refresh tokens have nothing left to renew.
        if payload.password is not None:
            revoke_all_sessions_for_user(
                db, user.id, reason=SessionRevocationReason.PASSWORD_CHANGED
            )
        elif payload.is_active is False:
            revoke_all_sessions_for_user(db, user.id, reason=SessionRevocationReason.DEACTIVATED)
        if payload.is_active is False:
            revoke_ended_credentials(
                db, audit=ctx, reason=CredentialRevocationReason.USER_DEACTIVATED, user_id=user.id
            )
        return _read(db, user)

    updated = _run_identity_command(db, principal, stage, operation="user.update")
    logger.info(
        "Updated user %s (display_name=%s, is_active=%s, password_set=%s)",
        user_id,
        payload.display_name is not None,
        payload.is_active,
        payload.password is not None,
    )
    return updated


@router.post("/users/{user_id}/invite", response_model=InviteIssued, responses=_USER_MISSING)
@limiter.limit(WRITE_LIMIT)
def invite_user(
    request: Request,
    user_id: UUID,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_platform_admin),
) -> InviteIssued:
    """Email a fresh onboarding link to an account without a usable sign-in.

    The new link retires every earlier invite and reset link of the account.

    Raises:
        HTTPException: 401 ``credential_revoked`` or 403 ``platform_admin_required``
            when live authority is gone; 404 ``user_not_found``; 409 ``user_inactive``,
            or ``demo_account`` for the demo account, which must never hold a password.
        Refusal: 409 ``user_has_password``; the account already has a sign-in method.
        CommandBusyError: A lock wait or the command budget ran out.
    """
    ctx = AuditContext.from_request(request, principal)

    def stage(deadline: float) -> tuple[InviteIssued, InviteEmail]:
        user = lock_existing_user(db, user_id)
        if not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail={"code": "user_inactive"}
            )
        _refuse_demo_account(user.email)
        invite = reissue_invite(db, user, password_allowed=password_allowed(db, user))
        record_invite_issued(db, ctx, user, expires_at=invite.expires_at, strict=True)
        return invite_response(invite), invite_email(user, invite)

    issued, email = _run_identity_command(db, principal, stage, operation="user.invite")
    email.queue(background_tasks)
    logger.info("Issued an invite link for user %s", user_id)
    return issued


@router.post(
    "/users/{user_id}/memberships",
    response_model=UserRead,
    responses={
        **_missing("No such account or workspace", "user_not_found", "workspace_not_found"),
        **validation_responses(UNKNOWN_ROLE),
    },
)
@limiter.limit(WRITE_LIMIT)
def assign_user_membership(
    request: Request,
    user_id: UUID,
    payload: MembershipAssignRequest,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_platform_admin),
) -> UserRead:
    """Grant or re-role one workspace membership; a grant that changes nothing is not recorded.

    Raises:
        HTTPException: 401 ``credential_revoked`` or 403 ``platform_admin_required``
            when live authority is gone; 404 ``user_not_found`` or
            ``workspace_not_found``; 409 ``demo_account`` for the demo account, which
            holds only its one viewer membership.
        Refusal: 422 ``unknown_role`` when the role has no vocabulary row.
        CommandBusyError: A lock wait or the command budget ran out.
    """
    ctx = AuditContext.from_request(request, principal)

    def stage(deadline: float) -> UserRead:
        user = lock_existing_user(db, user_id)
        _refuse_demo_account(user.email)
        assign_recorded_membership(
            db, ctx, user, workspace_id=payload.workspace_id, role_name=payload.role
        )
        return _read(db, user)

    granted = _run_identity_command(db, principal, stage, operation="user.membership.assign")
    logger.info("Granted user %s membership in workspace %s", user_id, payload.workspace_id)
    return granted


@router.delete(
    "/users/{user_id}/memberships/{workspace_id}",
    response_model=UserRead,
    responses=_missing("No such account or membership", "user_not_found", "membership_not_found"),
)
@limiter.limit(WRITE_LIMIT)
def revoke_user_membership(
    request: Request,
    user_id: UUID,
    workspace_id: UUID,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_platform_admin),
) -> UserRead:
    """Revoke one workspace membership by deactivating it; revoking it again changes nothing.

    Raises:
        HTTPException: 401 ``credential_revoked`` or 403 ``platform_admin_required``
            when live authority is gone; 404 ``user_not_found`` or
            ``membership_not_found``.
        CommandBusyError: A lock wait or the command budget ran out.
    """
    ctx = AuditContext.from_request(request, principal)

    def stage(deadline: float) -> UserRead:
        user = lock_existing_user(db, user_id)
        revoke_ended_credentials(
            db,
            audit=ctx,
            reason=CredentialRevocationReason.MEMBERSHIP_REVOKED,
            user_id=user.id,
            workspace_id=workspace_id,
        )
        if revoke_membership(db, user, workspace_id=workspace_id):
            record_membership_changed(
                db,
                ctx,
                user,
                event="membership_revoked",
                workspace_id=workspace_id,
                role=None,
                strict=True,
            )
        return _read(db, user)

    revoked = _run_identity_command(db, principal, stage, operation="user.membership.revoke")
    logger.info("Revoked user %s membership in workspace %s", user_id, workspace_id)
    return revoked


@router.post(
    "/users/{user_id}/api-tokens/{token_id}/revoke",
    response_model=DelegatedCredentialSummary,
    responses=refusal_responses(
        404, "The account holds no credential with this id", coded_refusal("not_found")
    ),
)
@limiter.limit(WRITE_LIMIT)
def revoke_user_api_token(
    request: Request,
    response: Response,
    user_id: UUID,
    token_id: UUID,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_platform_admin),
) -> DelegatedCredentialSummary:
    """Revoke one of an account's delegated credentials in any workspace.

    Revoking a revoked credential changes nothing and answers it as it stands.

    Raises:
        HTTPException: 401 ``credential_revoked`` or 403 ``platform_admin_required``
            when live authority is gone; 404 ``not_found`` when the account holds no
            credential with this id.
        CommandBusyError: A lock wait or the command budget ran out.
    """
    ctx = AuditContext.from_request(request, principal)

    def stage(deadline: float) -> DelegatedCredentialSummary:
        credential = revoke_credential(
            db,
            audit=ctx,
            credential_id=token_id,
            reason=CredentialRevocationReason.REVOKED_BY_PLATFORM_ADMIN,
            holder_id=user_id,
        )
        return summarize(db, credential)

    response.headers.update(NO_STORE)
    revoked = _run_identity_command(db, principal, stage, operation="user.api_token.revoke")
    logger.info("Revoked delegated credential %s of user %s", token_id, user_id)
    return revoked
