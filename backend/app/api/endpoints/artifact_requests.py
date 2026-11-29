"""Durable artifact materialization requests: rediscovery, reads and cancellation."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from app.api.command_routes import no_store_route, run_scoped_command, versioned_command_response
from app.core.authorization import require_workspace_technician, require_workspace_viewer
from app.core.commands import optional_idempotency_key
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db
from app.schemas.artifacts import (
    ARTIFACT_PAGE_MAX,
    ArtifactReceiptRead,
    ArtifactRequestPage,
    ArtifactRequestRead,
    ArtifactResultRead,
)
from app.schemas.auth import Principal
from app.services.artifact_requests import cancel_request, read_request, read_requests
from app.services.command_receipts import CommandRequest

router = APIRouter(route_class=no_store_route("invalid_artifact_request"))


@router.get(
    "/artifact-materialization-requests",
    response_model=ArtifactRequestPage,
    operation_id="list_artifact_materialization_requests",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_artifact_requests(
    request: Request,
    artifact_id: UUID | None = Query(None),
    state: str | None = Query(None, pattern="^(queued|running|succeeded|failed|cancelled)$"),
    limit: int = Query(25, ge=1, le=ARTIFACT_PAGE_MAX),
    cursor: str | None = Query(None, max_length=512),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> ArtifactRequestPage:
    """Rediscover this workspace's durable materialization requests newest first."""
    return read_requests(
        db, actor, artifact_id=artifact_id, state=state, limit=limit, cursor=cursor
    )


@router.get(
    "/artifact-materialization-requests/{request_id}",
    response_model=ArtifactRequestRead,
    operation_id="get_artifact_materialization_request",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_artifact_request(
    request: Request,
    request_id: UUID,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> ArtifactRequestRead:
    """Read one durable materialization request and its terminal outcome."""
    return read_request(db, actor, request_id)


@router.post(
    "/artifact-materialization-requests/{request_id}/cancel",
    response_model=ArtifactReceiptRead,
    operation_id="cancel_artifact_materialization_request",
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(DATA_LIMIT)
def post_artifact_request_cancel(
    request: Request,
    response: Response,
    request_id: UUID,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
    idempotency_key: str | None = Depends(optional_idempotency_key),
) -> ArtifactReceiptRead:
    """Request cancellation; a running attempt publishes nothing once it is cancelled."""
    command = CommandRequest(
        operation="artifacts.cancel_materialization",
        idempotency_key=idempotency_key,
        path={"request_id": str(request_id)},
        body={},
    )
    outcome = run_scoped_command(
        request,
        db,
        actor,
        command,
        handler=lambda context: cancel_request(db, context, request_id),
        check_visibility=lambda: read_request(db, actor, request_id),
        capability="artifacts",
        minimum_role="technician",
    )
    return versioned_command_response(
        response, outcome, ArtifactReceiptRead, ArtifactResultRead
    )
