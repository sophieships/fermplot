"""Token-fenced claims, heartbeats, guard checks and terminal control of response attempts.

Every write here names the attempt token so a stale attempt matches zero rows. Slot
release happens only with a verified child exit or a committed publication.
"""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from time import monotonic
from uuid import UUID, uuid4

from sqlalchemy import Connection, Engine, create_engine, func, select, text, update
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.core.authorization import assert_command_credential_current
from app.core.capabilities import require_capability_enabled
from app.models.domain import (
    RESPONSE_JOB_TERMINAL_STATES,
    AuditAction,
    ExperimentReferenceRun,
    ExperimentResponseDefinition,
    ExperimentResponseResult,
    ExperimentResponseSpecVersion,
    ResponseJob,
    ResponseJobAttempt,
    Run,
    TargetType,
)
from app.schemas.auth import Principal
from app.services.audit import stage_required_audit
from app.services.audit_context import AuditContext
from app.services.pilot_catalogue_plans import active_plan
from app.services.scientific_admission import (
    ACTIVE_LIMIT_PER_WORKSPACE,
    lock_workspace_control,
    occupied_slot_count,
)
from app.workers.process_identity import HostIdentity, process_start_ticks

DEFAULT_LEASE_SECONDS = 120
DEFAULT_HEARTBEAT_SECONDS = 20
MAX_ATTEMPTS = 3
SQL_DEADLINE_SECONDS = 300
WALL_DEADLINE_SECONDS = 600
TRANSIENT_FAILURES = frozenset(
    {"supervisor_lost", "lease_expired", "busy_contention", "catalogue_changed"}
)
PUBLISHED = "published"
CONTROL_LOCK_TIMEOUT_MS = 2_000
CONTROL_STATEMENT_TIMEOUT_MS = 5_000


class AttemptRefused(Exception):
    """The attempt may not continue or publish; ``code`` is a closed safe reason."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class ClaimedAttempt:
    """Immutable identity of one claimed attempt handed to the contained child."""

    attempt_id: UUID
    token: UUID
    job_id: UUID
    workspace_id: UUID
    experiment_id: UUID
    run_id: UUID
    response_id: UUID
    spec_version_id: UUID
    attempt_number: int
    claimed_at: datetime
    sql_deadline_at: datetime
    wall_deadline_at: datetime
    lease_seconds: int

    def as_dict(self) -> dict:
        """Serialise for the child handshake; every value is a string or integer."""
        return {
            "attempt_id": str(self.attempt_id),
            "token": str(self.token),
            "job_id": str(self.job_id),
            "workspace_id": str(self.workspace_id),
            "experiment_id": str(self.experiment_id),
            "run_id": str(self.run_id),
            "response_id": str(self.response_id),
            "spec_version_id": str(self.spec_version_id),
            "attempt_number": self.attempt_number,
            "claimed_at": self.claimed_at.isoformat(),
            "sql_deadline_at": self.sql_deadline_at.isoformat(),
            "wall_deadline_at": self.wall_deadline_at.isoformat(),
            "lease_seconds": self.lease_seconds,
        }

    @classmethod
    def from_dict(cls, payload: dict) -> ClaimedAttempt:
        """Rebuild the identity the supervisor serialised."""
        return cls(
            attempt_id=UUID(payload["attempt_id"]),
            token=UUID(payload["token"]),
            job_id=UUID(payload["job_id"]),
            workspace_id=UUID(payload["workspace_id"]),
            experiment_id=UUID(payload["experiment_id"]),
            run_id=UUID(payload["run_id"]),
            response_id=UUID(payload["response_id"]),
            spec_version_id=UUID(payload["spec_version_id"]),
            attempt_number=int(payload["attempt_number"]),
            claimed_at=datetime.fromisoformat(payload["claimed_at"]),
            sql_deadline_at=datetime.fromisoformat(payload["sql_deadline_at"]),
            wall_deadline_at=datetime.fromisoformat(payload["wall_deadline_at"]),
            lease_seconds=int(payload["lease_seconds"]),
        )


def _now() -> datetime:
    return datetime.now(timezone.utc)


def control_engine(database_url: str, application_name: str) -> Engine:
    """Create an unpooled engine for short fenced control writes under one visible name."""
    return create_engine(
        database_url,
        poolclass=NullPool,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={"application_name": application_name},
    )


def bound_control_session(db: Session) -> None:
    """Apply the short control-write timeouts to one transaction."""
    db.execute(text(f"SET LOCAL lock_timeout = {CONTROL_LOCK_TIMEOUT_MS}"))
    db.execute(text(f"SET LOCAL statement_timeout = {CONTROL_STATEMENT_TIMEOUT_MS}"))


def claim_next_attempt(
    db: Session,
    *,
    host: HostIdentity,
    supervisor_pid: int,
    supervisor_start_ticks: int,
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
    sql_deadline_seconds: int = SQL_DEADLINE_SECONDS,
    wall_deadline_seconds: int = WALL_DEADLINE_SECONDS,
) -> ClaimedAttempt | None:
    """Claim the oldest queued job of a workspace with a free slot and commit the claim.

    The deadlines are absolute from the claim and are never renewed.
    """
    workspaces = db.execute(
        select(ResponseJob.workspace_id)
        .where(ResponseJob.state == "queued", ResponseJob.cancel_requested_at.is_(None))
        .group_by(ResponseJob.workspace_id)
        .order_by(func.min(ResponseJob.created_at))
    ).scalars().all()
    for workspace_id in workspaces:
        bound_control_session(db)
        lock_workspace_control(db, workspace_id)
        if occupied_slot_count(db, workspace_id) >= ACTIVE_LIMIT_PER_WORKSPACE:
            db.rollback()
            continue
        job = db.execute(
            select(ResponseJob)
            .where(
                ResponseJob.workspace_id == workspace_id,
                ResponseJob.state == "queued",
                ResponseJob.cancel_requested_at.is_(None),
            )
            .order_by(ResponseJob.created_at, ResponseJob.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        ).scalar_one_or_none()
        if job is None:
            db.rollback()
            continue
        now = _now()
        attempt = ResponseJobAttempt(
            id=uuid4(),
            workspace_id=workspace_id,
            job_id=job.id,
            attempt_number=job.attempt_count + 1,
            token=uuid4(),
            service_instance_id=host.service_instance_id,
            host_boot_id=host.boot_id,
            pid_namespace_inode=host.pid_namespace_inode,
            supervisor_pid=supervisor_pid,
            supervisor_start_ticks=supervisor_start_ticks,
            claimed_at=now,
            sql_deadline_at=now + timedelta(seconds=sql_deadline_seconds),
            wall_deadline_at=now + timedelta(seconds=wall_deadline_seconds),
            lease_expires_at=now + timedelta(seconds=lease_seconds),
            heartbeat_at=now,
        )
        job.state = "running"
        job.attempt_count += 1
        job.control_revision += 1
        db.add(attempt)
        db.flush()
        claimed = ClaimedAttempt(
            attempt_id=attempt.id,
            token=attempt.token,
            job_id=job.id,
            workspace_id=workspace_id,
            experiment_id=job.experiment_id,
            run_id=job.run_id,
            response_id=job.response_id,
            spec_version_id=job.spec_version_id,
            attempt_number=attempt.attempt_number,
            claimed_at=now,
            sql_deadline_at=attempt.sql_deadline_at,
            wall_deadline_at=attempt.wall_deadline_at,
            lease_seconds=lease_seconds,
        )
        db.commit()
        return claimed
    db.rollback()
    return None


def _fenced_attempt_update(db: Session, attempt_id: UUID, token: UUID, values: dict) -> bool:
    result = db.execute(
        update(ResponseJobAttempt)
        .where(
            ResponseJobAttempt.id == attempt_id,
            ResponseJobAttempt.token == token,
            ResponseJobAttempt.finished_at.is_(None),
        )
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    return result.rowcount == 1


def heartbeat_attempt(db: Session, claimed: ClaimedAttempt) -> bool:
    """Renew the lease; false means cancellation, expiry or a superseded token."""
    now = _now()
    bound_control_session(db)
    result = db.execute(
        update(ResponseJobAttempt)
        .where(
            ResponseJobAttempt.id == claimed.attempt_id,
            ResponseJobAttempt.token == claimed.token,
            ResponseJobAttempt.finished_at.is_(None),
            ResponseJobAttempt.cancel_requested_at.is_(None),
            ResponseJobAttempt.lease_expires_at > now,
            ResponseJobAttempt.wall_deadline_at > now,
        )
        .values(
            heartbeat_at=now, lease_expires_at=now + timedelta(seconds=claimed.lease_seconds)
        )
        .execution_options(synchronize_session=False)
    )
    db.commit()
    return result.rowcount == 1


def record_child_identity(
    db: Session, claimed: ClaimedAttempt, *, child_pid: int, child_start_ticks: int
) -> bool:
    """Persist the verified child identity before the child is allowed to start."""
    bound_control_session(db)
    matched = _fenced_attempt_update(
        db,
        claimed.attempt_id,
        claimed.token,
        {"child_pid": child_pid, "child_start_ticks": child_start_ticks},
    )
    db.commit()
    return matched


def finish_attempt(
    db: Session,
    attempt_id: UUID,
    *,
    reason: str,
    exit_confirmed: bool,
    now: datetime | None = None,
) -> bool:
    """Mark an attempt finished and, with a verified child exit, release its slot."""
    moment = now or _now()
    values = {
        "finished_at": moment,
        "terminal_reason": reason,
        "backend_pid": None,
        "backend_start": None,
        "backend_application_name": None,
    }
    if exit_confirmed:
        values.update(exit_confirmed_at=moment, released_at=moment)
    result = db.execute(
        update(ResponseJobAttempt)
        .where(ResponseJobAttempt.id == attempt_id, ResponseJobAttempt.finished_at.is_(None))
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    return result.rowcount == 1


def release_attempt(db: Session, attempt_id: UUID, *, now: datetime | None = None) -> bool:
    """Release a finished attempt's slot after its child exit was verified."""
    moment = now or _now()
    result = db.execute(
        update(ResponseJobAttempt)
        .where(
            ResponseJobAttempt.id == attempt_id,
            ResponseJobAttempt.finished_at.is_not(None),
            ResponseJobAttempt.released_at.is_(None),
        )
        .values(exit_confirmed_at=moment, released_at=moment)
        .execution_options(synchronize_session=False)
    )
    return result.rowcount == 1


def record_job_failure(
    db: Session, job_id: UUID, *, code: str, actor_name: str, now: datetime | None = None
) -> str:
    """Route a failed attempt to cancellation, a bounded retry or terminal failure.

    Returns the resulting job state. A job that already left ``running`` is untouched.
    """
    moment = now or _now()
    job = db.execute(
        select(ResponseJob).where(ResponseJob.id == job_id).with_for_update()
    ).scalar_one()
    if job.state != "running":
        return job.state
    before = {"state": job.state, "attempt_count": job.attempt_count}
    if job.cancel_requested_at is not None:
        job.state = "cancelled"
        job.finished_at = moment
    elif code in TRANSIENT_FAILURES and job.attempt_count < MAX_ATTEMPTS:
        job.state = "queued"
    else:
        job.state = "failed"
        job.failure_code = code
        job.finished_at = moment
    job.control_revision += 1
    db.flush()
    stage_required_audit(
        db,
        ctx=AuditContext.from_worker(actor_name, job_id=job.id),
        action=AuditAction.UPDATE,
        target_type=TargetType.RESPONSE_JOB,
        target_id=str(job.id),
        before=before,
        after={
            "state": job.state,
            "attempt_count": job.attempt_count,
            "attempt_outcome": code,
            "control_revision": str(job.control_revision),
        },
        workspace_id=job.workspace_id,
    )
    return job.state


class ResponseAttemptGuard:
    """The attempt fence the retained-execution service calls at every checkpoint.

    ``register_backend`` and ``clear_backend`` write the scientific backend identity
    through the independent control engine; ``fence_publication`` locks response, job,
    attempt and active plan after the caller's experiment and run locks and verifies
    the token, lease, deadlines and cancellation state under those locks.
    """

    def __init__(
        self,
        control_engine: Engine,
        claimed: ClaimedAttempt,
        *,
        stop: threading.Event,
        wall_deadline_monotonic: float,
    ) -> None:
        self._control = control_engine
        self.claimed = claimed
        self._stop = stop
        self._deadline = wall_deadline_monotonic
        self.job: ResponseJob | None = None
        self.attempt: ResponseJobAttempt | None = None
        self.plan_registration_id: UUID | None = None

    def check_active(self) -> None:
        """Raise when the supervisor requested a stop or the wall deadline passed."""
        if self._stop.is_set():
            raise AttemptRefused("cancelled")
        if monotonic() > self._deadline:
            raise AttemptRefused("deadline_exceeded")

    def register_backend(self, connection: Connection) -> None:
        """Name the scientific connection and record its PID and start time."""
        application_name = f"fermplot-response:{self.claimed.attempt_id}"
        connection.execute(
            text("SELECT set_config('application_name', :name, false)"),
            {"name": application_name},
        )
        pid, backend_start = connection.execute(
            text(
                "SELECT pid, backend_start FROM pg_stat_activity WHERE pid = pg_backend_pid()"
            )
        ).one()
        with Session(self._control) as db:
            bound_control_session(db)
            matched = _fenced_attempt_update(
                db,
                self.claimed.attempt_id,
                self.claimed.token,
                {
                    "backend_pid": pid,
                    "backend_start": backend_start,
                    "backend_application_name": application_name,
                },
            )
            db.commit()
        if not matched:
            raise AttemptRefused("lease_lost")

    def clear_backend(self) -> None:
        """Forget the backend identity after its snapshot connection has closed."""
        with Session(self._control) as db:
            bound_control_session(db)
            _fenced_attempt_update(
                db,
                self.claimed.attempt_id,
                self.claimed.token,
                {"backend_pid": None, "backend_start": None, "backend_application_name": None},
            )
            db.commit()

    def fence_publication(self, db: Session) -> None:
        """Lock response, job, attempt and plan; refuse a stale, cancelled or expired attempt."""
        self.check_active()
        claimed = self.claimed
        definition = db.execute(
            select(ExperimentResponseDefinition)
            .where(
                ExperimentResponseDefinition.id == claimed.response_id,
                ExperimentResponseDefinition.workspace_id == claimed.workspace_id,
            )
            .with_for_update(read=True)
        ).scalar_one_or_none()
        if definition is None or definition.retired_at is not None:
            raise AttemptRefused("response_retired")
        latest = db.execute(
            select(ExperimentResponseSpecVersion.id)
            .where(ExperimentResponseSpecVersion.response_id == claimed.response_id)
            .order_by(ExperimentResponseSpecVersion.version.desc())
            .limit(1)
        ).scalar_one()
        if latest != claimed.spec_version_id:
            raise AttemptRefused("spec_version_stale")
        job = db.execute(
            select(ResponseJob).where(ResponseJob.id == claimed.job_id).with_for_update()
        ).scalar_one()
        attempt = db.execute(
            select(ResponseJobAttempt)
            .where(ResponseJobAttempt.id == claimed.attempt_id)
            .with_for_update()
        ).scalar_one()
        now = _now()
        if (
            attempt.token != claimed.token
            or attempt.finished_at is not None
            or attempt.cancel_requested_at is not None
            or job.cancel_requested_at is not None
            or job.state != "running"
        ):
            raise AttemptRefused("cancelled")
        if attempt.lease_expires_at <= now:
            raise AttemptRefused("lease_expired")
        if attempt.wall_deadline_at <= now:
            raise AttemptRefused("deadline_exceeded")
        plan = active_plan(db, lock=True)
        if plan is None or plan.registration.id != job.plan_registration_id:
            raise AttemptRefused("plan_changed")
        self.job, self.attempt, self.plan_registration_id = job, attempt, plan.registration.id


@dataclass(frozen=True)
class PublishedOutcome:
    """What the retained-execution service committed for this attempt."""

    execution_id: UUID
    result_id: UUID
    manifest_id: UUID
    run_revision: int
    catalog_epoch: int
    generation_matches: bool


def publish_job_outcome(
    db: Session,
    guard: ResponseAttemptGuard,
    published: PublishedOutcome,
    actor: Principal,
    *,
    now: datetime | None = None,
) -> bool:
    """Advance the conditional current pointer and finish the job on already-locked rows.

    Returns whether the current pointer advanced. Must run after
    ``guard.fence_publication`` in the same transaction; the caller commits.
    """
    moment = now or _now()
    job, attempt = guard.job, guard.attempt
    if job is None or attempt is None:
        raise AttemptRefused("fence_missing")
    version = db.get(ExperimentResponseSpecVersion, job.spec_version_id)
    run = db.execute(select(Run).where(Run.id == job.run_id)).scalar_one()
    referenced = (
        db.execute(
            select(ExperimentReferenceRun.id).where(
                ExperimentReferenceRun.experiment_id == job.experiment_id,
                ExperimentReferenceRun.run_id == job.run_id,
                ExperimentReferenceRun.removed_at.is_(None),
            )
        ).scalar_one_or_none()
        is not None
    )
    member = run.status != "archived" and (run.experiment_id == job.experiment_id or referenced)
    advanced = False
    if published.generation_matches and member:
        pointer = db.execute(
            select(ExperimentResponseResult)
            .where(
                ExperimentResponseResult.workspace_id == job.workspace_id,
                ExperimentResponseResult.response_id == job.response_id,
                ExperimentResponseResult.run_id == job.run_id,
            )
            .with_for_update()
        ).scalar_one_or_none()
        newer = pointer is None or (
            version.version >= pointer.spec_version
            and published.run_revision >= pointer.run_data_revision
            and published.catalog_epoch >= pointer.catalogue_epoch
        )
        if newer:
            if pointer is None:
                pointer = ExperimentResponseResult(
                    id=uuid4(),
                    workspace_id=job.workspace_id,
                    experiment_id=job.experiment_id,
                    response_id=job.response_id,
                    run_id=job.run_id,
                )
                db.add(pointer)
            pointer.spec_version_id = version.id
            pointer.spec_version = version.version
            pointer.analysis_run_id = published.execution_id
            pointer.analysis_result_id = published.result_id
            pointer.input_manifest_id = published.manifest_id
            pointer.job_id = job.id
            pointer.method = job.method
            pointer.implementation_digest = job.implementation_digest
            pointer.run_data_revision = published.run_revision
            pointer.catalogue_epoch = published.catalog_epoch
            pointer.plan_registration_id = job.plan_registration_id
            pointer.plan_digest = job.plan_digest
            pointer.published_at = moment
            advanced = True
    before = {"state": job.state}
    job.state = "succeeded"
    job.analysis_run_id = published.execution_id
    job.analysis_result_id = published.result_id
    job.finished_at = moment
    job.control_revision += 1
    db.flush()
    stage_required_audit(
        db,
        ctx=AuditContext.from_worker(actor.display_name, job_id=job.id),
        action=AuditAction.UPDATE,
        target_type=TargetType.RESPONSE_JOB,
        target_id=str(job.id),
        before=before,
        after={
            "state": job.state,
            "analysis_run_id": str(published.execution_id),
            "analysis_result_id": str(published.result_id),
            "input_manifest_id": str(published.manifest_id),
            "pointer_advanced": advanced,
            "control_revision": str(job.control_revision),
        },
        workspace_id=job.workspace_id,
    )
    require_capability_enabled("responses")
    assert_command_credential_current(actor)
    fenced = db.execute(
        update(ResponseJobAttempt)
        .where(
            ResponseJobAttempt.id == attempt.id,
            ResponseJobAttempt.token == guard.claimed.token,
            ResponseJobAttempt.finished_at.is_(None),
            ResponseJobAttempt.cancel_requested_at.is_(None),
            ResponseJobAttempt.lease_expires_at > moment,
            ResponseJobAttempt.wall_deadline_at > moment,
        )
        .values(heartbeat_at=moment)
        .execution_options(synchronize_session=False)
    )
    if fenced.rowcount != 1:
        raise AttemptRefused("publication_fence_failed")
    if not finish_attempt(db, attempt.id, reason=PUBLISHED, exit_confirmed=True, now=moment):
        raise AttemptRefused("publication_fence_failed")
    return advanced


def terminal_job_state(db: Session, job_id: UUID) -> str | None:
    """Return the job state when it is terminal, else None."""
    state = db.execute(select(ResponseJob.state).where(ResponseJob.id == job_id)).scalar_one()
    return state if state in RESPONSE_JOB_TERMINAL_STATES else None


def supervisor_alive(pid: int, start_ticks: int) -> bool:
    """Return whether the claiming supervisor process still exists on this host."""
    return process_start_ticks(pid) == start_ticks and os.path.exists(f"/proc/{pid}")
