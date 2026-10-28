"""Platform-admin review of sign-up requests: list, approve, decline."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.command_routes import run_platform_command
from app.api.endpoints.users import _serialize as serialize_user
from app.api.invites import invite_response, queue_invite_email
from app.core.authorization import require_platform_admin
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import AccessRequest
from app.schemas.access_requests import (
    AccessRequestApprove,
    AccessRequestApproved,
    AccessRequestDecided,
    AccessRequestListResponse,
    AccessRequestRead,
)
from app.schemas.auth import Principal
from app.services.access_requests import (
    PLATFORM_ADMIN_ROLE,
    AccessRequestConflictError,
    AccessRequestNotFoundError,
    AccessRequestNotPendingError,
    ApprovalResult,
    IssuedInvite,
    approve_access_request,
    decline_access_request,
    get_access_request,
    issue_invite,
    list_access_requests,
)
from app.services.audit_context import AuditContext
from app.services.retained_storage_operations import grant_default_workspace_budget
from app.services.identity_audit import (
    record_access_request_decided,
    record_invite_issued,
    record_user_created,
)
from app.services.users import DuplicateEmailError, UnknownRoleError, load_user_profile

logger = logging.getLogger(__name__)

# Platform-admin only regardless of the rollout flag, as in users.py: these routes
# create accounts and can grant platform admin.
router = APIRouter(dependencies=[Depends(require_platform_admin)])


def serialize_request(request: AccessRequest) -> AccessRequestRead:
    """Render one request row."""
    return AccessRequestRead(
        id=request.id,
        email=request.email,
        display_name=request.display_name,
        organization=request.organization,
        reason=request.reason,
        status=request.status,
        created_at=request.created_at,
        decided_at=request.decided_at,
        decided_by_user_id=request.decided_by_user_id,
        user_id=request.user_id,
    )


def _decider_id(principal: Principal) -> UUID:
    # decided_by_user_id references users, so a service principal cannot be recorded.
    if principal.principal_type != "user":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail={"code": "platform_admin_required"}
        )
    return principal.id


_REFUSALS: dict[type[Exception], tuple[int, str]] = {
    AccessRequestNotFoundError: (status.HTTP_404_NOT_FOUND, "access_request_not_found"),
    AccessRequestNotPendingError: (status.HTTP_409_CONFLICT, "access_request_not_pending"),
    DuplicateEmailError: (status.HTTP_409_CONFLICT, "email_already_exists"),
    AccessRequestConflictError: (status.HTTP_409_CONFLICT, "access_request_conflict"),
}


@contextmanager
def access_request_errors(request_id: UUID) -> Iterator[None]:
    """Translate a decision's domain refusals after the command rolled back."""
    try:
        yield
    except UnknownRoleError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "unknown_role", "message": str(exc)},
        ) from None
    except tuple(_REFUSALS) as exc:
        if isinstance(exc, AccessRequestConflictError):
            logger.warning("Approval of access request %s lost a concurrent write", request_id)
        status_code, code = _REFUSALS[type(exc)]
        raise HTTPException(status_code=status_code, detail={"code": code}) from None


@router.get("/access-requests", response_model=AccessRequestListResponse)
@limiter.limit(DATA_LIMIT)
def list_requests(
    request: Request,
    status_filter: Literal["pending", "approved", "declined", "all"] = Query(
        "pending", alias="status"
    ),
    db: Session = Depends(get_db),
) -> AccessRequestListResponse:
    """List sign-up requests, pending ones by default, newest first."""
    rows = list_access_requests(db, None if status_filter == "all" else status_filter)
    requests = [serialize_request(row) for row in rows]
    return AccessRequestListResponse(requests=requests, total=len(requests))


@router.post("/access-requests/{request_id}/approve", response_model=AccessRequestApproved)
@limiter.limit(WRITE_LIMIT)
def approve_request(
    request: Request,
    request_id: UUID,
    background_tasks: BackgroundTasks,
    payload: AccessRequestApprove | None = None,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_platform_admin),
) -> AccessRequestApproved:
    """Create the account, its workspace and any default storage allowance, then email an invite.

    The invite URL is also in the response: the mail hop is best effort.

    Raises:
        HTTPException: 401 ``credential_revoked`` or 403 ``platform_admin_required``
            when live authority is gone or the decider is not a user; 404
            ``access_request_not_found``; 409 ``access_request_not_pending``,
            ``email_already_exists`` or ``access_request_conflict``; 422
            ``unknown_role`` when the role vocabulary is missing a row.
        CommandBusyError: A lock wait or the command budget ran out.
    """
    options = payload or AccessRequestApprove()
    ctx = AuditContext.from_request(request, principal)

    def stage(deadline: float) -> tuple[AccessRequest, ApprovalResult, IssuedInvite]:
        decided_by = _decider_id(principal)
        access_request = get_access_request(db, request_id)
        try:
            result = approve_access_request(
                db,
                access_request,
                decided_by=decided_by,
                platform_admin=options.platform_admin,
                grant_demo_workspace=options.grant_demo_workspace,
                workspace_name=options.workspace_name,
            )
        except IntegrityError as exc:
            # Only these inserts can lose a concurrent create; an integrity failure
            # anywhere later in the decision is a fault and answers 500.
            raise AccessRequestConflictError(str(request_id)) from exc
        # Minted before the commit so a signing-secret fault cannot leave an approved
        # account behind with no way to reach it.
        invite = issue_invite(result.user)
        record_user_created(
            db,
            ctx,
            result.user,
            platform_roles=[PLATFORM_ADMIN_ROLE] if options.platform_admin else [],
            via="access_request_approval",
            strict=True,
        )
        budget = grant_default_workspace_budget(db, ctx, result.workspace.id)
        record_access_request_decided(
            db,
            ctx,
            access_request,
            details={
                "user_id": str(result.user.id),
                "workspace_id": str(result.workspace.id),
                "workspace_slug": result.workspace.slug,
                "platform_admin": options.platform_admin,
                "demo_workspace": result.demo_workspace is not None,
                "retained_limit_bytes": budget.retained_limit_bytes if budget else None,
            },
            strict=True,
        )
        record_invite_issued(db, ctx, result.user, expires_at=invite.expires_at, strict=True)
        return access_request, result, invite

    access_request, result, invite = run_platform_command(
        db, principal, handler=stage, errors=access_request_errors(request_id)
    )
    queue_invite_email(background_tasks, result.user, invite)
    logger.info(
        "Approved access request %s: user %s, workspace %s, platform_admin=%s, demo=%s",
        access_request.id,
        result.user.id,
        result.workspace.id,
        options.platform_admin,
        result.demo_workspace is not None,
    )
    return AccessRequestApproved(
        request=serialize_request(access_request),
        user=serialize_user(load_user_profile(db, result.user)),
        **invite_response(invite).model_dump(),
    )


@router.post("/access-requests/{request_id}/decline", response_model=AccessRequestDecided)
@limiter.limit(WRITE_LIMIT)
def decline_request(
    request: Request,
    request_id: UUID,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_platform_admin),
) -> AccessRequestDecided:
    """Decline a pending request. The requester is not told.

    Raises:
        HTTPException: 401 ``credential_revoked`` or 403 ``platform_admin_required``
            when live authority is gone or the decider is not a user; 404
            ``access_request_not_found``; 409 ``access_request_not_pending``.
        CommandBusyError: A lock wait or the command budget ran out.
    """
    ctx = AuditContext.from_request(request, principal)

    def stage(deadline: float) -> AccessRequest:
        decided_by = _decider_id(principal)
        access_request = get_access_request(db, request_id)
        decline_access_request(db, access_request, decided_by=decided_by)
        record_access_request_decided(db, ctx, access_request, strict=True)
        return access_request

    access_request = run_platform_command(
        db, principal, handler=stage, errors=access_request_errors(request_id)
    )
    logger.info("Declined access request %s", access_request.id)
    return AccessRequestDecided(request=serialize_request(access_request))
