"""Planning a batch of staged files, ingesting it a step at a time, and reading what became."""

from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from app.api.command_routes import BodyLimit, no_store_route
from app.api.refusals import coded_refusal, refusal_responses, validation_responses
from app.api.source_file_batch_commands import BATCH_INVALID, plan_batch
from app.api.source_file_batch_ingest import ingest_step
from app.core.authorization import active_workspace, require_workspace_technician
from app.core.commands import require_idempotency_key
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.kernel.refusals import Refusal, RefusalKind
from app.schemas.auth import Principal
from app.schemas.source_file_batches import (
    BATCH_BODY_BYTES,
    BATCH_ROWS_MAX,
    SourceFileBatchRead,
    SourceFileBatchReceiptRead,
    SourceFileBatchRequest,
)
from app.services.source_file_batches import batch_outcome

ROWS_EXCEEDED = "source_file_batch_rows_exceeded"
TOO_LARGE_CODE = "source_file_batch_too_large"
INVALID_REQUEST = "invalid_source_file_batch_request"

router = APIRouter(
    route_class=no_store_route(
        INVALID_REQUEST, max_body=BodyLimit(BATCH_BODY_BYTES, TOO_LARGE_CODE)
    )
)

_TEXT: dict[str, object] = {"type": "string"}
_INTEGER: dict[str, object] = {"type": "integer"}
_CODED: dict[str, object] = {"type": "object", "required": ["code"], "properties": {"code": _TEXT}}
_NOT_FOUND = refusal_responses(404, "Not in the active workspace", coded_refusal("not_found"))
_ROW_ERROR: dict[str, object] = {
    "type": "object",
    "required": ["pointer", "code", "source_file_id"],
    "properties": {"pointer": _TEXT, "code": _TEXT, "source_file_id": _TEXT},
}


@router.post(
    "/source-file-batches",
    response_model=SourceFileBatchReceiptRead,
    status_code=201,
    operation_id="plan_source_file_batch",
    responses={
        **_NOT_FOUND,
        **refusal_responses(
            409, "The revision cannot be read under now, or the key was reused", _CODED
        ),
        **refusal_responses(
            412, "A study's ETag is stale", coded_refusal("precondition_failed", etag=_TEXT)
        ),
        **refusal_responses(
            413, "The request body is over its bound", coded_refusal(TOO_LARGE_CODE)
        ),
        **refusal_responses(
            428, "A row's study has no ETag", coded_refusal("precondition_required")
        ),
        **validation_responses(
            coded_refusal(INVALID_REQUEST),
            coded_refusal(ROWS_EXCEEDED, limit=_INTEGER, found=_INTEGER),
            coded_refusal(
                BATCH_INVALID,
                errors={"type": "array", "items": _ROW_ERROR},
                error_total=_INTEGER,
            ),
        ),
    },
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(WRITE_LIMIT)
def plan_source_file_batch(
    request: Request,
    response: Response,
    body: SourceFileBatchRequest,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
    idempotency_key: str = Depends(require_idempotency_key),
):
    """Record where each staged file of a batch goes, under one approved revision.

    Each row sends one staged file the revision matches exactly to an existing run, a
    planned unit or a new run. Every row is checked before anything is written, and a
    refusal names each failing row. A file whose bytes are already in the workspace is
    skipped. Nothing is ingested until the batch's ingest steps run.
    """
    if len(body.rows) > BATCH_ROWS_MAX:
        raise Refusal(
            RefusalKind.INVALID, ROWS_EXCEEDED, limit=BATCH_ROWS_MAX, found=len(body.rows)
        )
    return plan_batch(
        request=request,
        response=response,
        db=db,
        actor=actor,
        idempotency_key=idempotency_key,
        body=body,
    )


@router.post(
    "/source-file-batches/{batch_id}/ingest",
    response_model=SourceFileBatchRead,
    operation_id="ingest_source_file_batch",
    responses={
        **_NOT_FOUND,
        **refusal_responses(409, "The upload volume cannot hold a file", _CODED),
        **validation_responses(coded_refusal(INVALID_REQUEST)),
    },
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(WRITE_LIMIT)
def ingest_source_file_batch(
    request: Request,
    batch_id: UUID,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
):
    """Run the upload command of each of the batch's next pending files, then read it.

    Each file is its own upload command, receipt and ingestion job, so one refused file
    is recorded with its code and the others go on. Call again while files are pending.
    """
    ingest_step(request, db, actor, batch_id)
    return batch_outcome(db, active_workspace(actor).id, batch_id)


@router.get(
    "/source-file-batches/{batch_id}",
    response_model=SourceFileBatchRead,
    operation_id="get_source_file_batch",
    responses={**_NOT_FOUND, **validation_responses(coded_refusal(INVALID_REQUEST))},
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(DATA_LIMIT)
def get_source_file_batch(
    request: Request,
    batch_id: UUID,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
):
    """Read each file of a batch: its status, run, latest job, and reasons grouped by code."""
    return batch_outcome(db, active_workspace(actor).id, batch_id)
