"""Writes to an ingestion generation that hold only while its job's claim does."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Callable
from uuid import UUID

from sqlalchemy import ColumnElement, exists, text, update
from sqlalchemy.orm import Session

from app.core.clock import statement_time
from app.core.ingestion_status import INGESTION_JOB, IngestionJobStatus
from app.core.state_machine import transition
from app.db.results import affected_rows
from app.models.domain import IngestionJob, Job

# Seconds, not the worker engine's half hour: a fenced write that waits longer than
# this outlives the lease it is renewing, and the row it would then write is one
# another attempt already owns.
LEASE_WRITE_STATEMENT_TIMEOUT_MS = 5_000
LEASE_WRITE_LOCK_TIMEOUT_MS = 2_000


class LeaseLostError(RuntimeError):
    """Raised when a fenced write finds the attempt no longer holds its job's claim."""


@dataclass(frozen=True)
class AttemptLease:
    """One claim of an ingestion job: the job's id and the lease token the claim issued."""

    job_id: UUID
    token: UUID


def bound_lease_session(db: Session) -> None:
    """Apply the lease-write statement and lock timeouts to one session."""
    db.execute(text(f"SET LOCAL statement_timeout = {LEASE_WRITE_STATEMENT_TIMEOUT_MS}"))
    db.execute(text(f"SET LOCAL lock_timeout = {LEASE_WRITE_LOCK_TIMEOUT_MS}"))


def holds_lease(lease: AttemptLease) -> ColumnElement[bool]:
    """Return the condition that the job is still held by this claim."""
    return exists().where(Job.id == lease.job_id, Job.lease_token == lease.token)


def fenced_job_move(
    db: Session,
    lease: AttemptLease,
    *,
    target: str,
    actor: str,
    values: Mapping[str, object],
) -> bool:
    """Move the generation out of ``pending`` with ``values``, only while the claim holds.

    Returns:
        Whether the fence matched.

    Raises:
        MoveRefused: ``INGESTION_JOB`` gives ``actor`` no move from ``pending`` to
            ``target``.
    """
    moved = transition(
        db,
        INGESTION_JOB,
        IngestionJob.status,
        where=IngestionJob.id == lease.job_id,
        source=IngestionJobStatus.PENDING,
        target=target,
        actor=actor,
        fences=[holds_lease(lease)],
        values=values,
    )
    return moved is not None


class AttemptProgress:
    """Commits an attempt's visible progress outside its scientific transaction."""

    def __init__(
        self,
        session_factory: Callable[[], Session],
        lease: AttemptLease,
    ) -> None:
        self._session_factory = session_factory
        self._lease = lease

    def record(self, job: IngestionJob) -> None:
        """Commit the attempt's step, step details and start time.

        Raises:
            LeaseLostError: When the fence matches no row, so this attempt no
                longer holds the job and must not publish anything.
        """
        db = self._session_factory()
        try:
            bound_lease_session(db)
            updated = affected_rows(
                db.execute(
                    update(IngestionJob)
                    .where(IngestionJob.id == self._lease.job_id, holds_lease(self._lease))
                    .values(
                        current_step=job.current_step,
                        step_details=job.step_details,
                        started_at=job.started_at,
                        updated_at=statement_time(),
                    )
                    .execution_options(synchronize_session=False)
                )
            )
            db.commit()
        finally:
            db.close()
        if updated != 1:
            raise LeaseLostError(
                f"Ingestion job {self._lease.job_id} is no longer held by this claim"
            )
