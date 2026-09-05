"""Lease-fenced writes to the ingestion job row of one worker attempt."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Callable
from uuid import UUID

from sqlalchemy import text, update
from sqlalchemy.orm import Session

from app.models.domain import IngestionJob

# A lease write that cannot finish in seconds has already lost the race it was
# renewing, and the heartbeat thread must not outlive the attempt it serves.
LEASE_WRITE_STATEMENT_TIMEOUT_MS = 5_000
LEASE_WRITE_LOCK_TIMEOUT_MS = 2_000


class LeaseLostError(RuntimeError):
    """Raised when a fenced write finds the attempt no longer owns its job."""


@dataclass(frozen=True)
class AttemptLease:
    """Identity of one worker attempt on one ingestion job."""

    job_id: UUID
    owner: str
    token: UUID | None


def bound_lease_session(db: Session) -> None:
    """Bound a lease write to the attempt's own lifetime."""
    execute = getattr(db, "execute", None)
    if not callable(execute):
        return
    execute(text(f"SET LOCAL statement_timeout = {LEASE_WRITE_STATEMENT_TIMEOUT_MS}"))
    execute(text(f"SET LOCAL lock_timeout = {LEASE_WRITE_LOCK_TIMEOUT_MS}"))


def fenced_job_update(
    db: Session,
    lease: AttemptLease,
    values: dict[str, object],
    *,
    unexpired_at: datetime | None = None,
):
    """Update the leased job row only while this attempt still owns it.

    ``unexpired_at`` additionally requires the lease to be live at that time.
    Publication requires it; recording a failure does not, because an expired
    lease nobody has reclaimed is still this attempt's to close out.
    """
    predicates = [
        IngestionJob.id == lease.job_id,
        IngestionJob.status == "running",
        IngestionJob.lease_owner == lease.owner,
        IngestionJob.lease_token == lease.token,
    ]
    if unexpired_at is not None:
        predicates.append(IngestionJob.lease_expires_at > unexpired_at)
    return db.execute(update(IngestionJob).where(*predicates).values(**values))


class AttemptProgress:
    """Commits an attempt's visible progress outside its scientific transaction."""

    def __init__(
        self,
        session_factory: Callable[[], Session],
        lease: AttemptLease,
        *,
        now: Callable[[], datetime],
    ):
        self._session_factory = session_factory
        self._lease = lease
        self._now = now

    def record(self, job: IngestionJob) -> None:
        """Commit the attempt's step and step details through a short-lived session.

        Raises:
            LeaseLostError: When the fence matches no row, so this attempt no
                longer owns the job and must not publish anything.
        """
        db = self._session_factory()
        try:
            bound_lease_session(db)
            updated = fenced_job_update(
                db,
                self._lease,
                {
                    "current_step": job.current_step,
                    "step_details": job.step_details,
                    "started_at": job.started_at,
                    "updated_at": self._now(),
                },
            ).rowcount
            db.commit()
        finally:
            db.close()
        if updated != 1:
            raise LeaseLostError(
                f"Ingestion job {self._lease.job_id} is no longer leased by "
                f"{self._lease.owner} on this attempt"
            )
