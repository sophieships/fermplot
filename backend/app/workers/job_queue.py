"""Claim, renew, finish, release and reap jobs, each write fenced by the lease token.

``docs/contracts/jobs.md`` holds the rules. Each function writes on its caller's
transaction; ``transact`` is how a worker thread commits one.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Container
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from time import monotonic
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import ColumnElement, Connection, Engine, and_, func, or_, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.attempt_policies import TERMINATE_GRACE_SECONDS, capped_backoff
from app.core.clock import database_now, statement_time
from app.core.job_status import JOB, JobActor, JobRefusal, JobState
from app.core.state_machine import move_locked
from app.db.results import affected_rows
from app.models.domain import Job
from app.services.command_receipts import CommandBusyError
from app.services.platform_commands import execute_bounded_command
from app.services.scientific_admission import lock_workspace_control
from app.workers.attempt_updates import (
    bound_control_session,
    name_backend,
    stop_registered_backend,
)
from app.workers.job_kinds import JobKind, kind_named, pool_kinds, registered_kinds

logger = logging.getLogger(__name__)
ADMIT_SCAN_LIMIT = 16
_TERMINATE_GRACE = timedelta(seconds=TERMINATE_GRACE_SECONDS)
_NO_BACKEND = {"backend_pid": None, "backend_start": None, "backend_application_name": None}
_OCCUPIES_SLOT = or_(Job.state == JobState.RUNNING, Job.backend_pid.is_not(None))
CONTROL_FAULTS = (DBAPIError, CommandBusyError)
WORKER_STOPPED = "worker_stopped"
SQL_DEADLINE_EXCEEDED = "sql_deadline_exceeded"
_ENDED_STATEMENT_SQLSTATES = frozenset({"57014", "57P01"})


def transact[Result](engine: Engine, work: Callable[[Session], Result]) -> Result:
    """Run ``work`` in one transaction on ``engine`` and commit it.

    Raises:
        DBAPIError: The database refused a statement.
        CommandBusyError: A lock or statement timeout or a deadlock ended the transaction.
    """
    with Session(engine) as db:
        return execute_bounded_command(db, lambda _deadline: work(db))


@dataclass(frozen=True)
class JobClaim:
    """Immutable identity of one claim of one job."""

    job_id: UUID
    workspace_id: UUID
    kind: str
    token: UUID
    attempt: int
    claimed_at: datetime
    sql_deadline_at: datetime | None
    wall_deadline_at: datetime | None
    lease_seconds: int
    payload: dict = field(repr=False)


class JobRefused(Exception):
    """The claim may not continue or publish; ``code`` is a stable reason.

    ``detail`` is a bounded JSON object the job keeps beside the code when it fails.
    """

    def __init__(self, code: str, detail: dict | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


def _claimable(kind: JobKind) -> tuple[ColumnElement[bool], ...]:
    return (
        Job.kind == kind.name,
        Job.state == JobState.QUEUED,
        Job.run_after <= statement_time(),
    )


def _admitted(db: Session, kind: JobKind, workspace_id: UUID) -> Job | None:
    """Lock the workspace's oldest claimable job that its slots and the kind's hook admit."""
    if kind.slots_per_workspace is not None:
        lock_workspace_control(db, workspace_id)
        pool = [other.name for other in pool_kinds(kind.pool)]
        occupied = db.execute(
            select(func.count(Job.id)).where(
                Job.workspace_id == workspace_id, Job.kind.in_(pool), _OCCUPIES_SLOT
            )
        ).scalar_one()
        if occupied >= kind.slots_per_workspace:
            return None
    after = 0
    for _ in range(ADMIT_SCAN_LIMIT):
        job = db.execute(
            select(Job)
            .where(*_claimable(kind), Job.workspace_id == workspace_id, Job.enqueue_order > after)
            .order_by(Job.enqueue_order)
            .limit(1)
            .with_for_update(skip_locked=True)
        ).scalar_one_or_none()
        if job is None or kind.admit is None or kind.admit(db, job):
            return job
        after = job.enqueue_order
    return None


def claim(db: Session, kind: JobKind, *, owner: str) -> JobClaim | None:
    """Claim the oldest due job of ``kind`` in the first workspace that has room for it.

    Workspaces are tried in the order of their oldest due job, so one at its slot limit
    does not hold the others back. A disabled kind claims nothing.
    """
    if kind.enabled is not None and not kind.enabled():
        return None
    bound_control_session(db)
    workspaces = (
        db.execute(
            select(Job.workspace_id)
            .where(*_claimable(kind))
            .group_by(Job.workspace_id)
            .order_by(func.min(Job.enqueue_order))
        )
        .scalars()
        .all()
    )
    policy = kind.policy
    for workspace_id in workspaces:
        # A savepoint, so passing a workspace over releases its control row and job locks.
        attempt = db.begin_nested()
        job = _admitted(db, kind, workspace_id)
        if job is None:
            attempt.rollback()
            continue
        now, token = database_now(db), uuid4()
        deadlines = {
            name: now + timedelta(seconds=seconds)
            for name, seconds in (
                ("sql_deadline_at", policy.sql_deadline_seconds),
                ("wall_deadline_at", policy.wall_deadline_seconds),
            )
            if seconds is not None
        }
        move_locked(
            job,
            JOB,
            Job.state,
            target=JobState.RUNNING,
            actor=JobActor.WORKER,
            values={
                "lease_token": token,
                "lease_owner": owner,
                "claimed_at": now,
                "lease_expires_at": now + timedelta(seconds=kind.lease_seconds),
                **deadlines,
            },
        )
        db.flush()
        attempt.commit()
        return JobClaim(
            job_id=job.id,
            workspace_id=workspace_id,
            kind=kind.name,
            token=token,
            attempt=job.attempt_count,
            claimed_at=now,
            sql_deadline_at=job.sql_deadline_at,
            wall_deadline_at=job.wall_deadline_at,
            lease_seconds=kind.lease_seconds,
            payload=dict(job.payload),
        )
    return None


def _leased(db: Session, claim: JobClaim) -> Job | None:
    """Lock the job while ``claim`` still holds its lease; a stale token matches nothing."""
    bound_control_session(db)
    return db.execute(
        select(Job)
        .where(Job.id == claim.job_id, Job.lease_token == claim.token)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()


def _lapse(job: Job, moment: datetime) -> JobRefusal | None:
    """Name the bound that ran out first by ``moment``; a tie is the deadline's."""
    lease, deadline = job.lease_expires_at, job.wall_deadline_at
    if deadline is not None and deadline <= moment and (lease is None or deadline <= lease):
        return JobRefusal.DEADLINE_EXCEEDED
    if lease is not None and lease <= moment:
        return JobRefusal.LEASE_EXPIRED
    return None


def _refusal(job: Job, moment: datetime) -> JobRefusal | None:
    if job.cancel_requested_at is not None:
        return JobRefusal.CANCELLED
    return _lapse(job, moment)


def heartbeat(db: Session, claim: JobClaim) -> JobRefusal | None:
    """Renew the lease from the database clock, or return why the claim may not continue."""
    job = _leased(db, claim)
    # Read after the row lock, so a wait for it cannot renew a lease that lapsed meanwhile.
    now = database_now(db)
    if job is None:
        return JobRefusal.LEASE_LOST
    refusal = _refusal(job, now)
    if refusal is None:
        job.lease_expires_at = now + timedelta(seconds=claim.lease_seconds)
        db.flush()
    return refusal


def _write_backend(db: Session, claim: JobClaim, values: dict) -> bool:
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
    return _write_backend(db, claim, _NO_BACKEND)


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


def publishable(db: Session, claim: JobClaim) -> Job:
    """Lock the claimed job before its kind publishes, in the transaction ``finish`` ends.

    Raises:
        JobRefused: The lease is lost or has run out, the deadline has passed or
            cancellation was requested.
    """
    job = _leased(db, claim)
    if job is None:
        raise JobRefused(JobRefusal.LEASE_LOST)
    refusal = _refusal(job, database_now(db))
    if refusal is not None:
        raise JobRefused(refusal)
    return job


def _free_slot(db: Session, job: Job) -> None:
    release = kind_named(job.kind).release
    if job.backend_pid is None and release is not None:
        release(db, job)


def _settle(
    db: Session,
    job: Job,
    target: JobState,
    *,
    backend_gone: bool,
    code: str | None = None,
    **values: Any,
) -> str:
    """Move a locked running job to ``target``, keeping an unconfirmed backend registered."""
    if backend_gone:
        values |= _NO_BACKEND
    move_locked(job, JOB, Job.state, target=target, actor=JobActor.WORKER, values=values)
    db.flush()
    _free_slot(db, job)
    settled = kind_named(job.kind).settled
    if code is not None and settled is not None:
        settled(db, job, code)
    return target


def _route(
    db: Session, job: Job, code: str, detail: dict | None, *, retryable: bool, backend_gone: bool
) -> str:
    """Cancel, requeue or fail a locked running job whose claim ended without publishing."""
    if job.cancel_requested_at is not None:
        return _settle(db, job, JobState.CANCELLED, backend_gone=backend_gone, code=code)
    if retryable and job.attempt_count < job.max_attempts:
        if not backend_gone:
            return JobState.RUNNING
        policy = kind_named(job.kind).policy
        delay = capped_backoff(
            job.attempt_count,
            base=policy.backoff_base_seconds,
            factor=policy.backoff_factor,
            cap=policy.backoff_cap_seconds,
        )
        return _settle(
            db,
            job,
            JobState.QUEUED,
            backend_gone=True,
            code=code,
            run_after=database_now(db) + timedelta(seconds=delay),
        )
    return _settle(
        db,
        job,
        JobState.FAILED,
        backend_gone=backend_gone,
        code=code,
        error_code=code,
        error_detail=detail,
    )


def finish(
    db: Session,
    claim: JobClaim,
    state: JobState,
    *,
    error_code: str | None = None,
    error_detail: dict | None = None,
    backend_confirmed: bool = True,
) -> str | None:
    """End the claimed job as ``succeeded``, ``failed`` or ``cancelled``.

    Returns the new state, or None when the claim no longer holds the lease.

    Raises:
        JobRefused: ``succeeded`` was asked for a job whose cancellation was requested
            or whose lease or deadline has run out.
    """
    job = _leased(db, claim)
    if job is None:
        return None
    if state == JobState.SUCCEEDED:
        refusal = _refusal(job, database_now(db))
        if refusal is not None:
            raise JobRefused(refusal)
    if state != JobState.FAILED:
        return _settle(db, job, state, backend_gone=backend_confirmed)
    return _settle(
        db,
        job,
        state,
        backend_gone=backend_confirmed,
        code=error_code,
        error_code=error_code,
        error_detail=error_detail,
    )


def release(
    db: Session,
    claim: JobClaim,
    code: str,
    *,
    detail: dict | None = None,
    backend_confirmed: bool = True,
) -> str | None:
    """End a claim that did not publish: cancel, requeue or fail its job.

    A retryable ``code`` stays ``running`` for ``reap`` while the backend is unconfirmed.
    Once the lease or the wall deadline has run out by the database clock, the bound that
    ran out first replaces ``code``, so the job ends as ``reap`` would end it.
    Returns the state, or None when the claim no longer holds the lease.
    """
    job = _leased(db, claim)
    if job is None:
        return None
    lapsed = _lapse(job, database_now(db))
    if lapsed is not None:
        code, detail = lapsed, None
    return _route(
        db,
        job,
        code,
        detail,
        retryable=code == JobRefusal.LEASE_EXPIRED or code in kind_named(job.kind).retryable,
        backend_gone=backend_confirmed,
    )


def _recover(db: Session, job: Job, now: datetime, running: Container[UUID | None]) -> bool:
    if job.state != JobState.RUNNING:
        if not stop_registered_backend(db, job, terminate=True):
            return False
        for name in _NO_BACKEND:
            setattr(job, name, None)
        db.flush()
        _free_slot(db, job)
        return True
    reason = _lapse(job, now)
    if reason is None:
        # Only the SQL deadline selected it: end the backend and leave the job to its owner.
        deadline = job.sql_deadline_at
        overdue = deadline is not None and deadline + _TERMINATE_GRACE <= now
        stop_registered_backend(db, job, terminate=overdue)
        return False
    if job.lease_token in running:
        return False
    gone = stop_registered_backend(db, job, terminate=True)
    state = _route(
        db, job, reason, None, retryable=reason == JobRefusal.LEASE_EXPIRED, backend_gone=gone
    )
    logger.warning("Reaped job %s (%s); now %s", job.id, reason, state)
    return state != JobState.RUNNING


def reap(db: Session, *, running: Container[UUID | None] = ()) -> int:
    """Recover jobs whose owner can no longer run them, and return how many it freed.

    ``running`` holds the lease tokens this process is itself running, which are left to
    their own loop.
    """
    bound_control_session(db)
    now = database_now(db)
    jobs = (
        db.execute(
            select(Job)
            .where(
                Job.kind.in_([kind.name for kind in registered_kinds()]),
                _OCCUPIES_SLOT,
                or_(
                    Job.state != JobState.RUNNING,
                    Job.lease_expires_at <= now,
                    Job.wall_deadline_at <= now,
                    and_(Job.sql_deadline_at <= now, Job.backend_pid.is_not(None)),
                ),
            )
            .order_by(Job.enqueue_order)
            .with_for_update(skip_locked=True)
        )
        .scalars()
        .all()
    )
    recovered = 0
    for job in jobs:
        try:
            with db.begin_nested():
                recovered += _recover(db, job, now, running)
        except DBAPIError:
            logger.exception("Job %s was not reaped; retrying on the next pass", job.id)
    return recovered
