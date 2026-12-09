"""Platform-admin review of sign-up requests: list, approve, decline."""

from __future__ import annotations

import logging
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Literal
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
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.endpoints.users import _serialize as serialize_user
from app.api.invites import invite_response, queue_invite_email
from app.api.refusals import TEXT, coded_refusal, refusal_responses, validation_responses
from app.core.authorization import require_platform_admin
from app.core.commands import optional_idempotency_key
from app.core.digests import canonical_request_hash
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.kernel.wire import REPLAYED_HEADER
from app.models.domain import AccessRequest, User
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
    approval_invite,
    approve_access_request,
    decline_access_request,
    get_access_request,
    list_access_requests,
    replayed_approval,
)
from app.services.audit_context import AuditContext
from app.services.global_commands import run_global_command
from app.services.identity_audit import (
    record_access_request_decided,
    record_invite_issued,
    record_user_created,
)
from app.services.retained_storage_operations import grant_default_workspace_budget
from app.services.users import (
    DuplicateEmailError,
    UnknownRoleError,
    load_user_profile,
    lock_identity_writes,
)

logger = logging.getLogger(__name__)

router = APIRouter(dependencies=[Depends(require_platform_admin)])
_REQUEST_MISSING = refusal_responses(
    404, "No such access request", coded_refusal("access_request_not_found")
)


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


@dataclass(frozen=True)
class _Approval:
    request: AccessRequest
    user: User
    invite: IssuedInvite
    created: ApprovalResult | None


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
def access_request_errors(request_id: UUID) -> Generator[None]:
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


@router.post(
    "/access-requests/{request_id}/approve",
    response_model=AccessRequestApproved,
    responses={
        **validation_responses(coded_refusal("unknown_role", message=TEXT)),
        **_REQUEST_MISSING,
    },
)
@limiter.limit(WRITE_LIMIT)
def approve_request(
    request: Request,
    response: Response,
    request_id: UUID,
    background_tasks: BackgroundTasks,
    payload: AccessRequestApprove | None = None,
    idempotency_key: str | None = Depends(optional_idempotency_key),
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_platform_admin),
) -> AccessRequestApproved:
    """Create the account, its workspace and any default storage allowance, then email an invite.

    The invite URL is also in the response: the mail hop is best effort. The same
    decider sending the same ``Idempotency-Key`` and options again gets the same answer
    with ``Command-Replayed: true``, and nothing is written or emailed.

    Raises:
        HTTPException: 401 ``credential_revoked`` or 403 ``platform_admin_required``
            when live authority is gone or the decider is not a user; 404
            ``access_request_not_found``; 409 ``access_request_not_pending``,
            ``email_already_exists``, ``access_request_conflict`` or
            ``idempotency_key_mismatch``; 422 ``unknown_role`` when the role
            vocabulary is missing a row, ``idempotency_key_invalid`` for a malformed key.
        CommandBusyError: A lock wait or the command budget ran out.
    """
    options = payload or AccessRequestApprove()
    ctx = AuditContext.from_request(request, principal)
    request_hash = canonical_request_hash(
        path={"request_id": str(request_id)}, body=options.model_dump(), precondition=None
    )

    def stage(deadline: float) -> _Approval:
        decided_by = _decider_id(principal)
        access_request = get_access_request(db, request_id)
        replayed = replayed_approval(
            db,
            access_request,
            decided_by=decided_by,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
        )
        if replayed is not None:
            return _Approval(access_request, replayed, approval_invite(access_request), None)
        try:
            result = approve_access_request(
                db,
                access_request,
                decided_by=decided_by,
                platform_admin=options.platform_admin,
                grant_demo_workspace=options.grant_demo_workspace,
                workspace_name=options.workspace_name,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
            )
        except IntegrityError as exc:
            # Only these inserts can lose a concurrent create; an integrity failure
            # anywhere later in the decision is a fault and answers 500.
            raise AccessRequestConflictError(str(request_id)) from exc
        # Minted before the commit so a signing-secret fault cannot leave an approved
        # account behind with no way to reach it.
        invite = approval_invite(access_request)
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
        return _Approval(access_request, result.user, invite, result)

    approval = run_global_command(
        db,
        principal,
        audit_operation="access_request.approve",
        handler=stage,
        serializer=lambda: lock_identity_writes(db),
        errors=access_request_errors(request_id),
    )
    if approval.created is None:
        response.headers[REPLAYED_HEADER] = "true"
    else:
        queue_invite_email(background_tasks, approval.user, approval.invite)
        logger.info(
            "Approved access request %s: user %s, workspace %s, platform_admin=%s, demo=%s",
            approval.request.id,
            approval.user.id,
            approval.created.workspace.id,
            options.platform_admin,
            approval.created.demo_workspace is not None,
        )
    return AccessRequestApproved(
        request=serialize_request(approval.request),
        user=serialize_user(load_user_profile(db, approval.user)),
        **invite_response(approval.invite).model_dump(),
    )


@router.post(
    "/access-requests/{request_id}/decline",
    response_model=AccessRequestDecided,
    responses=_REQUEST_MISSING,
)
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

    access_request = run_global_command(
        db,
        principal,
        audit_operation="access_request.decline",
        handler=stage,
        errors=access_request_errors(request_id),
    )
    logger.info("Declined access request %s", access_request.id)
    return AccessRequestDecided(request=serialize_request(access_request))
