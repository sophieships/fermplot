"""Enqueue a job, request its cancellation, and read it in its workspace."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.auth import active_workspace, assert_record_revision
from app.core.clock import statement_time
from app.core.job_status import JOB, JOB_LIVE, JOB_TERMINAL, JobActor, JobState
from app.core.request_logging import current_request_id
from app.core.state_machine import move_locked
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.models.domain import AuditAction, Job, TargetType
from app.schemas.auth import Principal
from app.services.audit import stage_required_audit
from app.services.command_receipts import CommandContext, CommandResult
from app.services.initiating_authority import initiating_authority_fields

_ROWS_PER_INSERT = 1_000
REQUEST_ID_PAYLOAD_KEY = "request_id"
JOB_WAKE_CHANNEL = "fermplot_job_wake"


def wake_on_commit(db: Session, kind: str) -> None:
    """Wake the loops of ``kind`` once the transaction of ``db`` commits."""
    db.execute(select(func.pg_notify(JOB_WAKE_CHANNEL, kind)))


@dataclass(frozen=True)
class NewJob:
    """What a command asks the queue to run.

    Attributes:
        kind: Registered kind.
        max_attempts: Claims allowed, from the kind's policy.
        id: Job identity, which the kind's subject row shares.
        payload: Arguments of a kind that has no subject row.
        dedupe_key: Identity of the work; a second live job with it is refused.
        run_after: Earliest claim time; the enqueue time when None.
    """

    kind: str
    max_attempts: int
    id: UUID = field(default_factory=uuid4)
    payload: Mapping[str, Any] = field(default_factory=dict)
    dedupe_key: str | None = None
    run_after: datetime | None = None


class JobAlreadyLive(Refusal):
    """A queued or running job of the kind already holds the dedupe key."""

    def __init__(self, job: "NewJob", holder: UUID) -> None:
        super().__init__(
            RefusalKind.CONFLICT,
            "job_already_live",
            job_kind=job.kind,
            dedupe_key=job.dedupe_key,
            job_id=str(holder),
        )


def _job_payload(arguments: Mapping[str, Any], request_id: str) -> dict[str, Any]:
    payload = dict(arguments)
    if request_id:
        payload[REQUEST_ID_PAYLOAD_KEY] = request_id
    else:
        payload.pop(REQUEST_ID_PAYLOAD_KEY, None)
    return payload


def _stage(
    db: Session,
    workspace_id: UUID,
    actor: Principal,
    receipt_id: UUID | None,
    jobs: Sequence[NewJob],
) -> list[UUID]:
    if not jobs:
        return []
    request_id = current_request_id()
    shared = {
        "workspace_id": workspace_id,
        "receipt_id": receipt_id,
        **initiating_authority_fields(actor),
    }
    rows = [
        {
            **shared,
            "id": job.id,
            "kind": job.kind,
            "max_attempts": job.max_attempts,
            "payload": _job_payload(job.payload, request_id),
            "dedupe_key": job.dedupe_key,
            "run_after": job.run_after if job.run_after is not None else statement_time(),
        }
        for job in jobs
    ]
    staged: set[UUID] = set()
    # One statement carries at most 65535 bound parameters.
    for start in range(0, len(rows), _ROWS_PER_INSERT):
        staged.update(
            db.execute(
                insert(Job)
                .values(rows[start : start + _ROWS_PER_INSERT])
                .on_conflict_do_nothing(
                    index_elements=[Job.workspace_id, Job.kind, Job.dedupe_key],
                    index_where=text("state IN ('queued','running')"),
                )
                .returning(Job.id)
            ).scalars()
        )
    refused = next((job for job in jobs if job.id not in staged), None)
    if refused is not None:
        holder = db.execute(
            select(Job.id).where(
                Job.workspace_id == workspace_id,
                Job.kind == refused.kind,
                Job.dedupe_key == refused.dedupe_key,
                JOB_LIVE.sql(Job.state),
            )
        ).scalar_one()
        raise JobAlreadyLive(refused, holder)
    return [job.id for job in jobs]


def enqueue_many(db: Session, context: CommandContext, jobs: Sequence[NewJob]) -> list[UUID]:
    """Stage every job on the command's transaction, or refuse them all.

    Nothing is committed: the rows commit or roll back with the command's receipt.

    Raises:
        JobAlreadyLive: A live job, or an earlier job of this call, holds a dedupe key.
    """
    return _stage(db, context.workspace_id, context.actor, context.receipt_id, jobs)


def enqueue_unreceipted(db: Session, actor: Principal, job: NewJob) -> UUID:
    """Stage one job no command asked for, in the actor's active workspace, with no receipt.

    Nothing is committed.

    Raises:
        JobAlreadyLive: A live job of the kind holds the dedupe key.
    """
    return _stage(db, active_workspace(actor).id, actor, None, [job])[0]


def enqueue(db: Session, context: CommandContext, job: NewJob) -> UUID:
    """Stage one job on the command's transaction.

    Raises:
        JobAlreadyLive: A live job of the kind holds the dedupe key.
    """
    return enqueue_many(db, context, [job])[0]


def visible_job(db: Session, workspace_id: UUID, job_id: UUID, *, lock: bool = False) -> Job:
    """Load a job of the workspace, optionally holding its row for update.

    Raises:
        NotVisible: The workspace has no such job.
    """
    statement = select(Job).where(Job.workspace_id == workspace_id, Job.id == job_id)
    if lock:
        statement = statement.with_for_update()
    job = db.execute(statement.execution_options(populate_existing=True)).scalar_one_or_none()
    if job is None:
        raise NotVisible()
    return job


def request_cancel(db: Session, job: Job) -> None:
    """Cancel a locked queued job or mark a locked running job for its next heartbeat."""
    if JOB_TERMINAL.holds(job.state) or job.cancel_requested_at is not None:
        return
    if job.state == JobState.QUEUED:
        move_locked(job, JOB, Job.state, target=JobState.CANCELLED, actor=JobActor.COMMAND)
    else:
        job.cancel_requested_at = statement_time()
        job.control_revision = Job.control_revision + 1
    db.flush()
    db.refresh(job)


def cancel_job(
    db: Session,
    context: CommandContext,
    job_id: UUID,
    *,
    target_type: TargetType,
    revision: Callable[[Job], int],
) -> CommandResult:
    """Cancel at the expected control revision and stage an audit only for a change."""
    job = visible_job(db, context.workspace_id, job_id, lock=True)
    previous_revision = revision(job)
    assert_record_revision(
        target_type.value, job.id, previous_revision, context.request.precondition
    )
    before = {"state": job.state, "cancel_requested_at": job.cancel_requested_at}
    request_cancel(db, job)
    current_revision = revision(job)
    if current_revision != previous_revision:
        requested_at = job.cancel_requested_at
        if requested_at is None:
            raise RuntimeError(f"Job {job.id} has no cancel request after cancellation")
        stage_required_audit(
            db,
            ctx=context.audit,
            action=AuditAction.UPDATE,
            target_type=target_type,
            target_id=str(job.id),
            before=before,
            after={
                "state": job.state,
                "cancel_requested_at": requested_at.isoformat(),
                "control_revision": str(current_revision),
                "receipt_id": str(context.receipt_id),
            },
            workspace_id=context.workspace_id,
        )
    return CommandResult(200, target_type.value, job.id, current_revision, None)
