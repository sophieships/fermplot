"""Durable artifact materialization requests: rediscovery, reads and cancellation."""

from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from sqlalchemy.orm import Session

from app.api.command_routes import no_store_route, run_scoped_command
from app.api.job_commands import JOB_CANCEL_RESPONSES, job_receipt
from app.auth import optional_idempotency_key
from app.core.authorization import require_workspace_technician, require_workspace_viewer
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db
from app.kernel.refusals import PreconditionRequiredError
from app.models.domain import TargetType
from app.schemas.artifacts import (
    ARTIFACT_PAGE_MAX,
    ArtifactRequestPage,
    ArtifactRequestRead,
)
from app.schemas.auth import Principal
from app.schemas.experiment_responses import JobCommandReceiptRead
from app.services.artifact_requests import public_revision, read_request, read_requests
from app.services.command_receipts import CommandRequest
from app.services.jobs import cancel_job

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
    response_model=JobCommandReceiptRead,
    operation_id="cancel_artifact_materialization_request",
    responses=JOB_CANCEL_RESPONSES,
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
    if_match: str | None = Header(None, alias="If-Match"),
) -> JobCommandReceiptRead:
    """Cancel a materialization job at its expected control revision."""

    def check_visibility() -> None:
        read_request(db, actor, request_id)
        # Older receipts can replay a cancellation submitted without a precondition.
        if if_match is None:
            raise PreconditionRequiredError()

    command = CommandRequest(
        operation="artifacts.cancel_materialization",
        idempotency_key=idempotency_key,
        path={"request_id": str(request_id)},
        body={},
        precondition=if_match,
    )
    outcome = run_scoped_command(
        request,
        db,
        actor,
        command,
        handler=lambda context: cancel_job(
            db,
            context,
            request_id,
            target_type=TargetType.ARTIFACT_REQUEST,
            revision=public_revision,
        ),
        check_visibility=check_visibility,
        capability="artifacts",
        minimum_role="technician",
    )
    return job_receipt(response, outcome)
