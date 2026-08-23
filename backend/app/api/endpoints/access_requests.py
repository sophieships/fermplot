"""Platform-admin review of sign-up requests: list, approve, decline."""

from __future__ import annotations

import logging
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.endpoints.users import _serialize as serialize_user
from app.api.invites import invite_response, queue_invite_email
from app.core.authorization import require_platform_admin_strict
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
    AccessRequestNotFoundError,
    AccessRequestNotPendingError,
    approve_access_request,
    decline_access_request,
    get_access_request,
    issue_invite,
    list_access_requests,
)
from app.services.audit_context import AuditContext
from app.services.identity_audit import (
    record_access_request_decided,
    record_invite_issued,
    record_user_created,
)
from app.services.users import DuplicateEmailError, UnknownRoleError, load_user_profile

logger = logging.getLogger(__name__)

# Same posture as the users router, for the same reason: these routes create
# accounts and can grant platform admin, so they are platform-admin only
# regardless of the rollout flag. The browser-origin check on their writes is
# TrustedOriginMiddleware's, applied to every unsafe method.
router = APIRouter(dependencies=[Depends(require_platform_admin_strict)])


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


def _load_request_or_404(db: Session, request_id: UUID) -> AccessRequest:
    try:
        return get_access_request(db, request_id)
    except AccessRequestNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "access_request_not_found"},
        ) from None


@router.get("/access-requests", response_model=AccessRequestListResponse)
@limiter.limit(DATA_LIMIT)
async def list_requests(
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
async def approve_request(
    request: Request,
    request_id: UUID,
    background_tasks: BackgroundTasks,
    payload: AccessRequestApprove | None = None,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_platform_admin_strict),
) -> AccessRequestApproved:
    """Create the account and its workspace, then email an invite.

    The invite URL is always in the response as well: the mail hop is best
    effort, and the admin may need to forward the link by hand.

    Raises:
        HTTPException: 404 ``access_request_not_found``; 409
            ``access_request_not_pending`` or ``email_already_exists``; 422
            ``unknown_role`` when the role vocabulary is missing a row.
    """
    options = payload or AccessRequestApprove()
    access_request = _load_request_or_404(db, request_id)
    try:
        result = approve_access_request(
            db,
            access_request,
            decided_by=principal.id,
            platform_admin=options.platform_admin,
            grant_demo_workspace=options.grant_demo_workspace,
            workspace_name=options.workspace_name,
        )
    except AccessRequestNotPendingError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "access_request_not_pending"},
        ) from None
    except DuplicateEmailError:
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
    except IntegrityError:
        # What the service's own checks cannot see: a concurrent account create
        # for the same address, or a concurrent slug collision. The rollback is
        # here, not in the service, for the reason users.py gives.
        db.rollback()
        logger.warning("Approval of access request %s lost a concurrent write", request_id)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "access_request_conflict"},
        ) from None
    # Minted before the commit: token issuance is pure and the user's id exists
    # once flushed, so a signing-secret fault (JWT_SECRET unset in a
    # disabled-mode deployment, say) cannot leave an approved account behind
    # with no way to reach it.
    invite = issue_invite(result.user)
    # Staged before the commit so an unauditable approval (AUDIT_STRICT) rolls
    # the whole decision back rather than leaving an account with no record of
    # who let it in.
    ctx = AuditContext.from_request(request, principal)
    record_user_created(
        db,
        ctx,
        result.user,
        platform_roles=[PLATFORM_ADMIN_ROLE] if options.platform_admin else [],
        via="access_request_approval",
    )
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
        },
    )
    record_invite_issued(db, ctx, result.user, expires_at=invite.expires_at)
    db.commit()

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
async def decline_request(
    request: Request,
    request_id: UUID,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_platform_admin_strict),
) -> AccessRequestDecided:
    """Decline a pending request. The requester is not told.

    Raises:
        HTTPException: 404 ``access_request_not_found``; 409
            ``access_request_not_pending``.
    """
    access_request = _load_request_or_404(db, request_id)
    try:
        decline_access_request(db, access_request, decided_by=principal.id)
    except AccessRequestNotPendingError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "access_request_not_pending"},
        ) from None
    record_access_request_decided(
        db, AuditContext.from_request(request, principal), access_request
    )
    db.commit()
    logger.info("Declined access request %s", access_request.id)
    return AccessRequestDecided(request=serialize_request(access_request))
