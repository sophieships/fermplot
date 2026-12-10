"""Record, stop and fence the scientific backend of a claim, each write fenced by the lease token.

``docs/contracts/scientific-response-jobs.md`` holds the rules; ``job_queue`` holds the claim
itself.
"""

from __future__ import annotations

import threading
from collections.abc import Mapping
from datetime import datetime
from time import monotonic

from sqlalchemy import Connection, Engine, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.clock import statement_time
from app.core.job_status import JobRefusal
from app.db.results import affected_rows
from app.models.domain import Job
from app.workers.attempt_updates import (
    NO_BACKEND,
    bound_control_session,
    name_backend,
    stop_registered_backend,
)
from app.workers.job_queue import JobClaim, JobRefused, transact

WORKER_STOPPED = "worker_stopped"
SQL_DEADLINE_EXCEEDED = "sql_deadline_exceeded"
_ENDED_STATEMENT_SQLSTATES = frozenset({"57014", "57P01"})


def _write_backend(
    db: Session, claim: JobClaim, values: Mapping[str, int | datetime | str | None]
) -> bool:
    bound_control_session(db)
    result = db.execute(
        update(Job)
        .where(Job.id == claim.job_id, Job.lease_token == claim.token)
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    return affected_rows(result) == 1


def register_backend(
    db: Session, claim: JobClaim, connection: Connection, application_name: str
) -> bool:
    """Name the scientific connection and record its backend on the job.

    False means the claim no longer holds the lease and nothing was recorded.
    """
    return _write_backend(db, claim, name_backend(connection, application_name))


def clear_backend(db: Session, claim: JobClaim) -> bool:
    """Forget the registered backend once its connection has closed."""
    return _write_backend(db, claim, NO_BACKEND)


def stop_backend(db: Session, claim: JobClaim, *, terminate: bool) -> bool:
    """Cancel or terminate the claim's registered backend; True means it is confirmed gone."""
    bound_control_session(db)
    job = db.execute(
        select(Job).where(Job.id == claim.job_id, Job.lease_token == claim.token)
    ).scalar_one_or_none()
    return job is None or stop_registered_backend(db, job, terminate=terminate)


class ClaimGuard:
    """The fence a claim's scientific read calls at every checkpoint.

    It registers the read's backend on the job, so the watch and the reaper can end it.
    The watch renews the lease; a checkpoint reads only local bounds. While a backend is
    registered, the claim's SQL deadline applies at every checkpoint.
    """

    def __init__(
        self,
        control: Engine,
        claim: JobClaim,
        *,
        stop: threading.Event,
        wall_deadline_monotonic: float,
        application_prefix: str,
    ) -> None:
        self._control = control
        self.claim = claim
        self._stop = stop
        self._deadline = wall_deadline_monotonic
        self._sql_deadline = wall_deadline_monotonic
        if claim.sql_deadline_at is not None and claim.wall_deadline_at is not None:
            self._sql_deadline -= (claim.wall_deadline_at - claim.sql_deadline_at).total_seconds()
        self._application_name = f"{application_prefix}:{claim.token}"
        self._backend_registered = False
        self._backend_was_registered = False

    def check_active(self) -> None:
        """Raise on a stop request, the wall deadline, or the SQL deadline while reading.

        Raises:
            JobRefused: The claim may not continue.
        """
        if self._stop.is_set():
            raise JobRefused(WORKER_STOPPED)
        now = monotonic()
        if now > self._deadline:
            raise JobRefused(JobRefusal.DEADLINE_EXCEEDED)
        if self._backend_registered and now > self._sql_deadline:
            raise JobRefused(SQL_DEADLINE_EXCEEDED)

    def register_backend(self, connection: Connection) -> None:
        """Name the scientific connection and record it on the job, so the reaper can end it.

        Raises:
            JobRefused: The claim no longer holds the lease.
        """
        if not transact(
            self._control,
            lambda db: register_backend(db, self.claim, connection, self._application_name),
        ):
            raise JobRefused(JobRefusal.LEASE_LOST)
        self._backend_registered = self._backend_was_registered = True
        self.check_active()

    def clear_backend(self) -> None:
        """Forget the backend once its snapshot connection has closed."""
        self._backend_registered = False
        transact(self._control, lambda db: clear_backend(db, self.claim))

    def ended_at_sql_deadline(self, exc: DBAPIError) -> bool:
        """Say whether ``exc`` ended a read with a registered backend past the SQL deadline."""
        return self._backend_was_registered and ended_at_sql_deadline(
            self._control, self.claim, exc
        )


def _sql_deadline_passed(db: Session, claim: JobClaim) -> bool:
    bound_control_session(db)
    return bool(
        db.scalar(
            select(Job.sql_deadline_at <= statement_time()).where(
                Job.id == claim.job_id, Job.lease_token == claim.token
            )
        )
    )


def ended_at_sql_deadline(control: Engine, claim: JobClaim, exc: DBAPIError) -> bool:
    """Say whether ``exc`` cancelled a statement or terminated its backend past the SQL deadline.

    The deadline is the job row's, on the database clock, as ``reap`` reads it.
    """
    return getattr(exc.orig, "sqlstate", None) in _ENDED_STATEMENT_SQLSTATES and transact(
        control, lambda db: _sql_deadline_passed(db, claim)
    )
