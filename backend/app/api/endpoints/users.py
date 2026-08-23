"""Platform-admin endpoints for accounts, passwords, and workspace membership."""

from __future__ import annotations

import logging
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.api.invites import invite_response, queue_invite_email
from app.core.authorization import require_platform_admin_strict
from app.models.domain import User
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.schemas.access_requests import InviteIssued
from app.schemas.auth import Principal
from app.services.access_requests import issue_invite
from app.services.audit_context import AuditContext
from app.services.identity_audit import (
    record_invite_issued,
    record_membership_changed,
    record_user_created,
    record_user_updated,
    user_snapshot,
)
from app.services.sessions import (
    REASON_DEACTIVATED,
    REASON_PASSWORD_CHANGED,
    revoke_all_sessions_for_user,
)
from app.schemas.users import (
    MembershipAssignRequest,
    UserCreateRequest,
    UserListResponse,
    UserMembershipRead,
    UserRead,
    UserUpdateRequest,
)
from app.services.users import (
    DuplicateEmailError,
    MembershipNotFoundError,
    UnknownRoleError,
    UserNotFoundError,
    UserProfile,
    WorkspaceNotFoundError,
    assign_membership,
    create_user,
    get_user,
    list_user_profiles,
    load_user_profile,
    revoke_membership,
    update_user,
)

logger = logging.getLogger(__name__)

# Every route on this router is platform-admin only, unconditionally: the
# staged require_platform_admin no-ops until the Wave 3 flag flip, and a user
# directory must not be readable in the meantime.
#
# The browser-origin check these writes also need (they mint platform admins and
# set arbitrary passwords on the caller's ambient session cookie) is not
# declared here: TrustedOriginMiddleware applies it to every unsafe method.
router = APIRouter(dependencies=[Depends(require_platform_admin_strict)])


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


def _load_user_or_404(db: Session, user_id: UUID) -> User:
    """Load one account or raise the 404 the endpoints share.

    Raises:
        HTTPException: 404 ``user_not_found``.
    """
    try:
        return get_user(db, user_id)
    except UserNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "user_not_found"},
        ) from None


@router.get("/users", response_model=UserListResponse)
@limiter.limit(DATA_LIMIT)
async def list_users(
    request: Request,
    db: Session = Depends(get_db),
) -> UserListResponse:
    """List every account with its platform roles and workspace memberships."""
    users = [_serialize(profile) for profile in list_user_profiles(db)]
    return UserListResponse(users=users, total=len(users))


@router.post("/users", response_model=UserRead, status_code=status.HTTP_201_CREATED)
@limiter.limit(WRITE_LIMIT)
async def create_user_account(
    request: Request,
    payload: UserCreateRequest,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_platform_admin_strict),
) -> UserRead:
    """Create an account with a password and its platform role grants.

    Raises:
        HTTPException: 409 ``email_already_exists`` when the address is taken;
            422 ``unknown_role`` when a requested role has no vocabulary row.
    """
    try:
        user = create_user(
            db,
            email=payload.email,
            display_name=payload.display_name,
            password=payload.password,
            platform_roles=payload.platform_roles,
        )
    except DuplicateEmailError:
        # The rollback lives here, not in the service: the service documents
        # that the endpoint owns the transaction, and a rollback inside it would
        # silently discard a future caller's other writes.
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "email_already_exists"},
        ) from None
    except UnknownRoleError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "unknown_role", "message": str(exc)},
        ) from None
    record_user_created(
        db,
        AuditContext.from_request(request, principal),
        user,
        platform_roles=list(payload.platform_roles),
        via="admin_create",
    )
    db.commit()
    logger.info("Created user %s", user.id)
    return _serialize(load_user_profile(db, user))


@router.patch("/users/{user_id}", response_model=UserRead)
@limiter.limit(WRITE_LIMIT)
async def update_user_account(
    request: Request,
    user_id: UUID,
    payload: UserUpdateRequest,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_platform_admin_strict),
) -> UserRead:
    """Rename an account, activate or deactivate it, or set its password.

    Raises:
        HTTPException: 404 ``user_not_found``.
    """
    user = _load_user_or_404(db, user_id)
    before = user_snapshot(user)
    update_user(
        db,
        user,
        display_name=payload.display_name,
        is_active=payload.is_active,
        password=payload.password,
    )
    record_user_updated(db, AuditContext.from_request(request, principal), user, before=before)
    # Either change ends the account's live sessions: a new password must not
    # leave a session opened under the old one renewable, and a deactivated
    # account's refresh tokens have nothing left to renew.
    if payload.password is not None:
        revoke_all_sessions_for_user(db, user.id, reason=REASON_PASSWORD_CHANGED)
    elif payload.is_active is False:
        revoke_all_sessions_for_user(db, user.id, reason=REASON_DEACTIVATED)
    db.commit()
    # Logged unconditionally and before the read-back. Deactivation — the one
    # change here that can lock a person out — was the only write on this router
    # that recorded nothing; and the profile read runs after the commit, so a
    # failure there returns 500 for a change that already landed. Without this
    # line that leaves no trace at all.
    logger.info(
        "Updated user %s (display_name=%s, is_active=%s, password_set=%s)",
        user.id,
        payload.display_name is not None,
        payload.is_active,
        payload.password is not None,
    )
    return _serialize(load_user_profile(db, user))


@router.post("/users/{user_id}/invite", response_model=InviteIssued)
@limiter.limit(WRITE_LIMIT)
async def invite_user(
    request: Request,
    user_id: UUID,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_platform_admin_strict),
) -> InviteIssued:
    """Email an account a fresh link to set its password, and return that link.

    Works whether or not the account already has a password, which makes this
    the administrative "send them a reset link" as well as the re-send for an
    invite that never arrived. Issuing a new link does not retire an older
    unused one; setting the password does.

    Raises:
        HTTPException: 404 ``user_not_found``; 409 ``user_inactive`` for a
            deactivated account, whose invite would be refused on acceptance.
    """
    user = _load_user_or_404(db, user_id)
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "user_inactive"},
        )
    invite = issue_invite(user)
    # The only write this route makes is the audit row, and it needs a commit
    # of its own: a link that can set a password is worth a line in the chain.
    record_invite_issued(
        db, AuditContext.from_request(request, principal), user, expires_at=invite.expires_at
    )
    db.commit()
    queue_invite_email(background_tasks, user, invite)
    logger.info("Issued an invite link for user %s", user.id)
    return invite_response(invite)


@router.post("/users/{user_id}/memberships", response_model=UserRead)
@limiter.limit(WRITE_LIMIT)
async def assign_user_membership(
    request: Request,
    user_id: UUID,
    payload: MembershipAssignRequest,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_platform_admin_strict),
) -> UserRead:
    """Grant or re-role one workspace membership.

    Raises:
        HTTPException: 404 ``user_not_found`` or ``workspace_not_found``;
            422 ``unknown_role``.
    """
    user = _load_user_or_404(db, user_id)
    try:
        assign_membership(
            db,
            user,
            workspace_id=payload.workspace_id,
            role_name=payload.role,
        )
    except WorkspaceNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "workspace_not_found"},
        ) from None
    except UnknownRoleError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "unknown_role", "message": str(exc)},
        ) from None
    record_membership_changed(
        db,
        AuditContext.from_request(request, principal),
        user,
        event="membership_assigned",
        workspace_id=payload.workspace_id,
        role=payload.role,
    )
    db.commit()
    logger.info("Granted user %s membership in workspace %s", user.id, payload.workspace_id)
    return _serialize(load_user_profile(db, user))


@router.delete("/users/{user_id}/memberships/{workspace_id}", response_model=UserRead)
@limiter.limit(WRITE_LIMIT)
async def revoke_user_membership(
    request: Request,
    user_id: UUID,
    workspace_id: UUID,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_platform_admin_strict),
) -> UserRead:
    """Revoke one workspace membership by deactivating it.

    Raises:
        HTTPException: 404 ``user_not_found`` or ``membership_not_found``.
    """
    user = _load_user_or_404(db, user_id)
    try:
        revoke_membership(db, user, workspace_id=workspace_id)
    except MembershipNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "membership_not_found"},
        ) from None
    record_membership_changed(
        db,
        AuditContext.from_request(request, principal),
        user,
        event="membership_revoked",
        workspace_id=workspace_id,
        role=None,
    )
    db.commit()
    logger.info("Revoked user %s membership in workspace %s", user.id, workspace_id)
    return _serialize(load_user_profile(db, user))
