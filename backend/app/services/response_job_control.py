"""Read and cancel scalar response jobs through their recorded control revision."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.authorization import workspace_not_found
from app.core.job_status import JOB_TERMINAL
from app.kernel.wire import versioned_etag
from app.models.domain import AuditAction, Job, ResponseJob, TargetType
from app.services.audit import stage_required_audit
from app.services.command_receipts import (
    CommandContext,
    CommandResult,
    PreconditionFailedError,
    PreconditionRequiredError,
)
from app.services.jobs import request_cancel

JOB_ETAG_KIND = "response_job"


def visible_job(
    db: Session, workspace_id: UUID, job_id: UUID, *, lock: bool = False
) -> tuple[ResponseJob, Job]:
    """Load a visible response job and its job row, optionally holding the job row."""
    statement = (
        select(ResponseJob, Job)
        .join(Job, Job.id == ResponseJob.id)
        .where(ResponseJob.workspace_id == workspace_id, ResponseJob.id == job_id)
    )
    if lock:
        statement = statement.with_for_update(of=Job)
    row = db.execute(statement.execution_options(populate_existing=True)).one_or_none()
    if row is None:
        raise workspace_not_found()
    subject, job = row
    return subject, job


def job_etag(job: Job) -> str:
    """Return the public control ETag heartbeats never invalidate."""
    return versioned_etag(JOB_ETAG_KIND, job.id, job.control_revision)


def cancel_job(db: Session, context: CommandContext, job_id: UUID) -> CommandResult:
    """Request cancellation at the expected control revision; terminal jobs are a no-op."""
    _, job = visible_job(db, context.workspace_id, job_id, lock=True)
    etag = job_etag(job)
    if context.request.precondition is None:
        raise PreconditionRequiredError()
    if context.request.precondition != etag:
        raise PreconditionFailedError(current_record_revision=job.control_revision, etag=etag)
    if JOB_TERMINAL.holds(job.state) or job.cancel_requested_at is not None:
        return CommandResult(200, JOB_ETAG_KIND, job.id, job.control_revision, None)
    before = {"state": job.state, "cancel_requested_at": None}
    job = request_cancel(db, context.workspace_id, job_id)
    requested_at = job.cancel_requested_at
    if requested_at is None:
        raise RuntimeError(f"Job {job.id} has no cancel request after cancellation")
    stage_required_audit(
        db,
        ctx=context.audit,
        action=AuditAction.UPDATE,
        target_type=TargetType.RESPONSE_JOB,
        target_id=str(job.id),
        before=before,
        after={
            "state": job.state,
            "cancel_requested_at": requested_at.isoformat(),
            "control_revision": str(job.control_revision),
            "receipt_id": str(context.receipt_id),
        },
        workspace_id=context.workspace_id,
    )
    return CommandResult(200, JOB_ETAG_KIND, job.id, job.control_revision, None)
