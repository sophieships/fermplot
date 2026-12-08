"""Read scalar response jobs and their control ETags."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.authorization import workspace_not_found
from app.kernel.wire import versioned_etag
from app.models.domain import Job, ResponseJob, TargetType


def visible_job(db: Session, workspace_id: UUID, job_id: UUID) -> tuple[ResponseJob, Job]:
    """Load a visible response job and its job row."""
    statement = (
        select(ResponseJob, Job)
        .join(Job, Job.id == ResponseJob.id)
        .where(ResponseJob.workspace_id == workspace_id, ResponseJob.id == job_id)
    )
    row = db.execute(statement.execution_options(populate_existing=True)).one_or_none()
    if row is None:
        raise workspace_not_found()
    subject, job = row
    return subject, job


def job_etag(job: Job) -> str:
    """Return the public control ETag heartbeats never invalidate."""
    return versioned_etag(TargetType.RESPONSE_JOB.value, job.id, job.control_revision)
