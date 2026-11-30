"""Lease-fenced writes to the ingestion job row of one worker attempt."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Callable
from uuid import UUID

from sqlalchemy import ColumnElement, text, update
from sqlalchemy.orm import Session

from app.core.clock import statement_time
from app.core.ingestion_status import INGESTION_JOB, IngestionJobStatus
from app.core.state_machine import transition
from app.db.results import affected_rows
from app.models.domain import IngestionJob

# Seconds, not the worker engine's half hour: a fenced write that waits longer than
# this outlives the lease it is renewing, and the row it would then write is one
# another attempt already owns.
LEASE_WRITE_STATEMENT_TIMEOUT_MS = 5_000
LEASE_WRITE_LOCK_TIMEOUT_MS = 2_000


class LeaseLostError(RuntimeError):
    """Raised when a fenced write finds the attempt no longer owns its job."""


@dataclass(frozen=True)
class AttemptLease:
    """Identity of one worker attempt on one ingestion job."""

    job_id: UUID
    owner: str
    token: UUID


def bound_lease_session(db: Session) -> None:
    """Apply the lease-write statement and lock timeouts to one session."""
    db.execute(text(f"SET LOCAL statement_timeout = {LEASE_WRITE_STATEMENT_TIMEOUT_MS}"))
    db.execute(text(f"SET LOCAL lock_timeout = {LEASE_WRITE_LOCK_TIMEOUT_MS}"))


def _lease_fences(lease: AttemptLease, *, require_unexpired: bool) -> list[ColumnElement[bool]]:
    fences = [
        IngestionJob.lease_owner == lease.owner,
        IngestionJob.lease_token == lease.token,
    ]
    if require_unexpired:
        fences.append(IngestionJob.lease_expires_at > statement_time())
    return fences


def fenced_job_move(
    db: Session,
    lease: AttemptLease,
    *,
    target: str,
    actor: str,
    values: Mapping[str, object],
    require_unexpired: bool = False,
) -> bool:
    """Move the leased job out of ``running`` with ``values``, only while this attempt owns it.

    ``require_unexpired`` also requires the lease to be live on the database clock. Publication
    passes it; recording a failure does not, because an expired lease no other
    worker has reclaimed is still this attempt's to close out.

    Returns:
        Whether the fence matched.

    Raises:
        MoveRefused: ``INGESTION_JOB`` gives ``actor`` no move from ``running`` to
            ``target``.
    """
    moved = transition(
        db,
        INGESTION_JOB,
        IngestionJob.status,
        where=IngestionJob.id == lease.job_id,
        source=IngestionJobStatus.RUNNING,
        target=target,
        actor=actor,
        fences=_lease_fences(lease, require_unexpired=require_unexpired),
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
                longer owns the job and must not publish anything.
        """
        db = self._session_factory()
        try:
            bound_lease_session(db)
            updated = affected_rows(
                db.execute(
                    update(IngestionJob)
                    .where(
                        IngestionJob.id == self._lease.job_id,
                        IngestionJob.status == IngestionJobStatus.RUNNING,
                        *_lease_fences(self._lease, require_unexpired=False),
                    )
                    .values(
                        current_step=job.current_step,
                        step_details=job.step_details,
                        started_at=job.started_at,
                        updated_at=statement_time(),
                    )
                )
            )
            db.commit()
        finally:
            db.close()
        if updated != 1:
            raise LeaseLostError(
                f"Ingestion job {self._lease.job_id} is no longer leased by "
                f"{self._lease.owner} on this attempt"
            )
