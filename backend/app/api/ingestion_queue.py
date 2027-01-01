"""The one active generation per source that every command queueing ingestion work keeps."""

import logging
from collections.abc import Callable
from uuid import UUID

from fastapi import HTTPException, Request, Response, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.command_routes import run_scoped_command
from app.auth import apply_receipt_headers, scope_workspace_query, workspace_not_found
from app.core.ingestion_status import INGESTION_ACTIVE
from app.models.domain import DataSource, IngestionJob
from app.schemas.auth import Principal
from app.schemas.ingestion import IngestionAcceptedResponse
from app.services.command_receipts import (
    CommandContext,
    CommandOutcome,
    CommandRequest,
    CommandResult,
)

logger = logging.getLogger(__name__)

ACTIVE_SOURCE_CONSTRAINT = "uq_ingestion_jobs_active_source"


def active_ingestion_job(
    db: Session,
    data_source_id: UUID | str,
    *,
    exclude_job_id: UUID | str | None = None,
) -> IngestionJob | None:
    """Return the generation currently active on this source, if there is one."""
    query = db.query(IngestionJob).filter(
        IngestionJob.data_source_id == data_source_id,
        INGESTION_ACTIVE.sql(IngestionJob.status),
    )
    if exclude_job_id is not None:
        query = query.filter(IngestionJob.id != exclude_job_id)
    return query.order_by(IngestionJob.created_at.desc(), IngestionJob.id.desc()).first()


def _is_active_source_conflict(exc: IntegrityError) -> bool:
    """Return whether this violation is the one active generation per source.

    Any other integrity error is a defect rather than a race, and reporting it as
    an active sibling would hide it behind a conflict the client can retry.
    """
    diagnostics = getattr(getattr(exc, "orig", None), "diag", None)
    return getattr(diagnostics, "constraint_name", None) == ACTIVE_SOURCE_CONSTRAINT


def already_active(
    data_source_id: UUID | str,
    active_job: IngestionJob | None,
) -> HTTPException:
    """Build the 409 that names the generation currently active on this source.

    `job_id` is null when the winning generation finished between the violation
    and this read, which means the caller may retry immediately.
    """
    if active_job is None:
        logger.warning(
            "Ingestion on source %s lost the race, but no active generation remains "
            "to name; the winner already finished",
            data_source_id,
        )
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={
            "code": "ingestion_already_active",
            "data_source_id": str(data_source_id),
            "job_id": str(active_job.id) if active_job is not None else None,
            "message": "This data source already has active ingestion work",
        },
    )


def refuse_active_generation(
    db: Session,
    data_source_id: UUID | str,
    *,
    exclude_job_id: UUID | None = None,
) -> None:
    """Refuse queueing on a source that already has a pending or running generation."""
    if (
        db.query(DataSource.removed_at)
        .filter(DataSource.id == data_source_id)
        .with_for_update(read=True)
        .scalar()
        is not None
    ):
        raise workspace_not_found()
    active_job = active_ingestion_job(db, data_source_id, exclude_job_id=exclude_job_id)
    if active_job is not None:
        raise already_active(data_source_id, active_job)


def run_queue_command(
    request: Request,
    db: Session,
    actor: Principal,
    command: CommandRequest,
    *,
    handler: Callable[[CommandContext], CommandResult],
    check_visibility: Callable[[], object],
    source_of: Callable[[], UUID],
    minimum_role: str,
    exclude_job_id: UUID | None = None,
) -> CommandOutcome:
    """Run one command that queues ingestion work on the scoped runner.

    The unique index on a source's active generation, not the precondition, enforces one
    active job; its violation is named after the runner's rollback, as the aborted
    transaction cannot read the winner.
    """
    try:
        return run_scoped_command(
            request,
            db,
            actor,
            command,
            handler=handler,
            check_visibility=check_visibility,
            minimum_role=minimum_role,
            capability=None,
        )
    except IntegrityError as exc:
        if not _is_active_source_conflict(exc):
            logger.error("Unexpected integrity error in %s", command.operation, exc_info=True)
            raise
        source_id = source_of()
        raise already_active(
            source_id, active_ingestion_job(db, source_id, exclude_job_id=exclude_job_id)
        ) from exc


def accepted_job(db: Session, principal: Principal, job_id: UUID) -> IngestionAcceptedResponse:
    """Answer the job a queue write's receipt names, as it now stands."""
    row = (
        scope_workspace_query(
            db.query(IngestionJob, DataSource.run_id).join(
                DataSource, IngestionJob.data_source_id == DataSource.id
            ),
            DataSource.workspace_id,
            principal,
        )
        .filter(IngestionJob.id == job_id)
        .first()
    )
    if row is None:
        raise workspace_not_found()
    job, run_id = row
    return IngestionAcceptedResponse(
        id=str(job.id),
        data_source_id=str(job.data_source_id),
        run_id=str(run_id),
        status=job.live_status,
        current_step=job.current_step,
        created_at=job.created_at,
        completed_at=job.completed_at,
    )


def ingestion_command(
    request: Request,
    response: Response,
    db: Session,
    actor: Principal,
    command: CommandRequest,
    *,
    handler: Callable[[CommandContext], CommandResult],
    check_visibility: Callable[[], object],
    source_of: Callable[[], UUID],
    exclude_job_id: UUID | None = None,
) -> IngestionAcceptedResponse:
    """Run one technician queue write and answer its job as it now stands."""
    outcome = run_queue_command(
        request,
        db,
        actor,
        command,
        handler=handler,
        check_visibility=check_visibility,
        source_of=source_of,
        minimum_role="technician",
        exclude_job_id=exclude_job_id,
    )
    apply_receipt_headers(response, outcome.receipt, replayed=outcome.replayed)
    job_id = outcome.receipt.result_id
    if job_id is None:
        raise ValueError("Ingestion receipt is missing its result_id")
    return accepted_job(db, actor, job_id)
