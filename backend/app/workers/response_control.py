"""Scalar response computation as a job kind: its body, its publication fence and its audit.

The body rechecks the initiating credential and the pinned method, plan, version and
dependencies, reserves retained storage, and prepares the execution in a read-only
scientific snapshot whose backend it registers on the job so the reaper can end it.
Publication is one transaction that locks the response, the claimed job, its subject row,
the run's current pointer and the active plan, installs the execution, advances the
pointer when this job is newer, and ends the job ``succeeded``. A claim whose lease was
lost or ran out, or whose job was cancelled, publishes nothing.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from time import monotonic
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import Connection, Engine, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.attempt_policies import FAMILY_POLICIES, FamilyPolicy
from app.core.authorization import (
    assert_deferred_credential_current,
    assert_live_workspace_authority,
)
from app.core.capabilities import configured_capabilities, require_capability_enabled
from app.core.clock import database_now
from app.core.digests import ASCII_COMPACT_FINITE, canonical_bytes
from app.core.env import env_float, env_int
from app.core.job_status import JobRefusal, JobState
from app.core.response_job_status import (
    RESPONSE_JOB_KIND,
    RESPONSE_TRANSIENT_FAILURES,
    ResponseFailureCode,
)
from app.db.database import DATABASE_URL
from app.db.transaction_budget import TransactionBudgetExceeded, transaction_budget
from app.kernel.database_waits import is_bounded_wait_error
from app.models.domain import (
    AuditAction,
    Experiment,
    ExperimentResponseDefinition,
    ExperimentResponseResult,
    ExperimentResponseSpecVersion,
    Job,
    ResponseJob,
    Run,
    TargetType,
)
from app.schemas.auth import Principal
from app.schemas.scientific_specs import ScientificSpecV1
from app.services.audit import stage_required_audit
from app.services.audit_context import AuditContext
from app.services.experiment_responses import latest_spec_version
from app.services.initiating_authority import initiating_actor
from app.services.pilot_catalogue_plans import active_plan, registered_plan
from app.services.retained_execution import (
    RESOLVER_IMPLEMENTATION_DIGEST,
    PublishedScalarExecution,
    begin_retained_publication,
    prepare_retained_scalar,
    publish_retained_scalar,
)
from app.services.retained_storage import (
    MAX_RETAINED_BYTES,
    RetainedStorageError,
    abandon_scientific_reservation,
    reserve_scientific_storage,
    retained_file_exclusion,
)
from app.services.scientific_admission import ACTIVE_LIMIT_PER_WORKSPACE
from app.services.scientific_catalog import CatalogueEpochChanged, read_catalog_epoch
from app.services.scientific_methods import IMPLEMENTATION_DIGEST
from app.services.upload_storage import resolve_upload_storage_dir
from app.workers import job_queue
from app.workers.attempt_updates import (
    CONTROL_LOCK_TIMEOUT_MS,
    bound_control_session,
    control_engine,
)
from app.workers.job_kinds import JobKind, register_kind
from app.workers.job_queue import JobClaim, JobRefused, transact
from app.workers.response_run import response_run_state

logger = logging.getLogger(__name__)
PUBLICATION_BUDGET_MS = 60_000
BACKEND_APPLICATION_PREFIX = "fermplot-response"
WORKER_ACTOR = "job-worker"
_CODES = frozenset(ResponseFailureCode)


@dataclass(frozen=True)
class _Request:
    """The immutable subject row of the claimed job, read once before the work."""

    experiment_id: UUID
    run_id: UUID
    response_id: UUID
    spec_version_id: UUID


def _refuse(code: ResponseFailureCode | JobRefusal, **detail: object) -> JobRefused:
    return JobRefused(code, dict(detail) if detail else None)


class ResponseGuard:
    """The fence the retained-execution service calls at every checkpoint.

    The watch renews the lease; a checkpoint reads only local bounds. While a backend is
    registered, the claim's SQL deadline applies at every checkpoint. ``fence_publication``
    locks response, job, subject, pointer and active plan after the caller's experiment
    and run locks, and refuses a claim that may no longer publish.
    """

    def __init__(
        self,
        control: Engine,
        claim: JobClaim,
        request: _Request,
        *,
        stop: threading.Event,
        wall_deadline_monotonic: float,
    ) -> None:
        self._control = control
        self.claim = claim
        self.request = request
        self._stop = stop
        self._deadline = wall_deadline_monotonic
        self._sql_deadline = wall_deadline_monotonic
        if claim.sql_deadline_at is not None and claim.wall_deadline_at is not None:
            self._sql_deadline -= (
                claim.wall_deadline_at - claim.sql_deadline_at
            ).total_seconds()
        self._backend_registered = False
        self.job: Job | None = None
        self.subject: ResponseJob | None = None
        self.pointer: ExperimentResponseResult | None = None
        self.member = False
        self.editable = False

    def check_active(self) -> None:
        """Raise on a stop request, the wall deadline, or the SQL deadline while reading.

        Raises:
            JobRefused: The claim may not continue.
        """
        if self._stop.is_set():
            raise _refuse(ResponseFailureCode.WORKER_STOPPED)
        now = monotonic()
        if now > self._deadline:
            raise _refuse(ResponseFailureCode.DEADLINE_EXCEEDED)
        if self._backend_registered and now > self._sql_deadline:
            raise _refuse(ResponseFailureCode.SQL_DEADLINE_EXCEEDED)

    def register_backend(self, connection: Connection) -> None:
        """Name the scientific connection and record it on the job, so the reaper can end it.

        Raises:
            JobRefused: The claim no longer holds the lease.
        """
        name = f"{BACKEND_APPLICATION_PREFIX}:{self.claim.token}"
        if not transact(
            self._control,
            lambda db: job_queue.register_backend(db, self.claim, connection, name),
        ):
            raise _refuse(ResponseFailureCode.LEASE_LOST)
        self._backend_registered = True
        self.check_active()

    def clear_backend(self) -> None:
        """Forget the backend once its snapshot connection has closed."""
        self._backend_registered = False
        transact(self._control, lambda db: job_queue.clear_backend(db, self.claim))

    def fence_publication(self, db: Session) -> None:
        """Lock response, job, subject, pointer and plan; refuse a claim that may not publish.

        Raises:
            JobRefused: The response was retired or revised, the plan changed, or the
                claim lost its lease, ran out of it or was cancelled.
        """
        self.check_active()
        request, workspace_id = self.request, self.claim.workspace_id
        definition = db.execute(
            select(ExperimentResponseDefinition)
            .where(
                ExperimentResponseDefinition.id == request.response_id,
                ExperimentResponseDefinition.workspace_id == workspace_id,
            )
            .with_for_update(read=True)
        ).scalar_one_or_none()
        if definition is None or definition.retired_at is not None:
            raise _refuse(ResponseFailureCode.RESPONSE_RETIRED)
        if latest_spec_version(db, request.response_id).id != request.spec_version_id:
            raise _refuse(ResponseFailureCode.SPEC_VERSION_STALE)
        self.job = job_queue.publishable(db, self.claim)
        self.subject = db.execute(
            select(ResponseJob).where(ResponseJob.id == self.claim.job_id).with_for_update()
        ).scalar_one()
        self.pointer = db.execute(
            select(ExperimentResponseResult)
            .where(
                ExperimentResponseResult.workspace_id == workspace_id,
                ExperimentResponseResult.response_id == request.response_id,
                ExperimentResponseResult.run_id == request.run_id,
            )
            .with_for_update()
        ).scalar_one_or_none()
        self.editable, self.member = response_run_state(db, self.subject)
        plan = active_plan(db, lock=True)
        if plan is None or plan.registration.id != self.subject.plan_registration_id:
            raise _refuse(ResponseFailureCode.PLAN_CHANGED)


def _advance_pointer(
    db: Session,
    guard: ResponseGuard,
    job: Job,
    subject: ResponseJob,
    published: PublishedScalarExecution,
) -> bool:
    pointer = guard.pointer
    if not (published.generation_matches and guard.member and guard.editable):
        return False
    version = db.get_one(ExperimentResponseSpecVersion, subject.spec_version_id)
    if pointer is not None:
        previous_order = db.execute(
            select(Job.enqueue_order).where(Job.id == pointer.job_id)
        ).scalar_one()
        if not (
            job.enqueue_order >= previous_order
            and version.version >= pointer.spec_version
            and int(published.run_revision) >= pointer.run_data_revision
            and published.catalog_epoch >= pointer.catalogue_epoch
        ):
            return False
    else:
        pointer = ExperimentResponseResult(
            id=uuid4(),
            workspace_id=subject.workspace_id,
            experiment_id=subject.experiment_id,
            response_id=subject.response_id,
            run_id=subject.run_id,
        )
        db.add(pointer)
    pointer.spec_version_id = version.id
    pointer.spec_version = version.version
    pointer.analysis_run_id = published.execution_id
    pointer.analysis_result_id = published.result_id
    pointer.input_manifest_id = published.manifest_id
    pointer.job_id = subject.id
    pointer.method = subject.method
    pointer.implementation_digest = subject.implementation_digest
    pointer.run_data_revision = int(published.run_revision)
    pointer.catalogue_epoch = published.catalog_epoch
    pointer.plan_registration_id = subject.plan_registration_id
    pointer.plan_digest = subject.plan_digest
    pointer.published_at = database_now(db)
    return True


def publish_job_outcome(
    db: Session, guard: ResponseGuard, published: PublishedScalarExecution, actor: Principal
) -> bool:
    """Record the result on the rows the fence holds and end the job ``succeeded``.

    Returns whether the run's current pointer advanced. Runs after
    ``guard.fence_publication`` in the same transaction and takes no new row locks.

    Raises:
        JobRefused: The fence did not run, the claim may no longer publish, or the
            credential or the responses capability is gone.
    """
    job, subject = guard.job, guard.subject
    if job is None or subject is None:
        raise _refuse(ResponseFailureCode.FENCE_MISSING)
    advanced = _advance_pointer(db, guard, job, subject, published)
    subject.analysis_run_id = published.execution_id
    subject.analysis_result_id = published.result_id
    db.flush()
    if job_queue.finish(db, guard.claim, JobState.SUCCEEDED) is None:
        raise _refuse(ResponseFailureCode.PUBLICATION_FENCE_FAILED)
    stage_required_audit(
        db,
        ctx=AuditContext.from_worker(actor.display_name, job_id=job.id),
        action=AuditAction.UPDATE,
        target_type=TargetType.RESPONSE_JOB,
        target_id=str(job.id),
        before={"state": JobState.RUNNING},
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
    assert_deferred_credential_current(db, actor)
    return advanced


def _resolve(control: Engine, claim: JobClaim):
    """Recheck the live credential, capability, method, dependencies, plan and version."""
    with Session(control) as db:
        bound_control_session(db)
        job = db.get(Job, claim.job_id)
        if job is None or job.lease_token != claim.token:
            raise _refuse(JobRefusal.LEASE_LOST)
        if job.cancel_requested_at is not None:
            raise _refuse(JobRefusal.CANCELLED)
        subject = db.get_one(ResponseJob, claim.job_id)
        actor = initiating_actor(db, job)
        assert_live_workspace_authority(db, actor, "scientist")
        require_capability_enabled("responses")
        if subject.implementation_digest != IMPLEMENTATION_DIGEST or (
            subject.resolver_implementation_digest is not None
            and subject.resolver_implementation_digest != RESOLVER_IMPLEMENTATION_DIGEST
        ):
            raise _refuse(ResponseFailureCode.IMPLEMENTATION_CHANGED)
        if subject.dependency_digest is not None and (
            db.scalar(select(Run.data_revision).where(
                Run.id == subject.run_id, Run.workspace_id == subject.workspace_id,
            )) != subject.run_data_revision
            or read_catalog_epoch(db) != subject.catalogue_epoch
        ):
            raise _refuse(ResponseFailureCode.DEPENDENCIES_CHANGED)
        plan = active_plan(db)
        if plan is None or plan.registration.id != subject.plan_registration_id:
            raise _refuse(ResponseFailureCode.PLAN_CHANGED)
        version = db.get(ExperimentResponseSpecVersion, subject.spec_version_id)
        if version is None or latest_spec_version(db, subject.response_id).id != version.id:
            raise _refuse(ResponseFailureCode.SPEC_VERSION_STALE)
        spec = ScientificSpecV1.model_validate_json(
            canonical_bytes(version.spec, ASCII_COMPACT_FINITE)
        )
        request = _Request(
            experiment_id=subject.experiment_id,
            run_id=subject.run_id,
            response_id=subject.response_id,
            spec_version_id=subject.spec_version_id,
        )
        dependencies = (
            (subject.run_data_revision, subject.catalogue_epoch,
             subject.resolver_implementation_digest)
            if subject.dependency_digest is not None else None
        )
        catalogue_plan = registered_plan(plan.registration)
        db.rollback()
    return request, actor, spec, catalogue_plan, dependencies


def _compute(
    claim: JobClaim,
    control: Engine,
    science: Engine,
    *,
    storage_root: Path,
    max_retained_bytes: int,
    stop: threading.Event,
    wall_deadline_monotonic: float,
) -> None:
    request, actor, spec, plan, dependencies = _resolve(control, claim)
    guard = ResponseGuard(
        control, claim, request, stop=stop, wall_deadline_monotonic=wall_deadline_monotonic
    )
    guard.check_active()
    reservation_id = reserve_scientific_storage(
        science,
        actor,
        request_id=claim.job_id,
        attempt_id=claim.token,
        max_bytes=max_retained_bytes,
        storage_root=storage_root,
    )
    committed = False
    try:
        prepared = prepare_retained_scalar(
            science,
            actor,
            request.run_id,
            spec,
            reservation_id,
            guard,
            catalogue_plan=plan,
            storage_root=storage_root,
        )
        if dependencies is not None and dependencies != (
            int(prepared.context.run_revision),
            prepared.context.catalogue_epoch,
            prepared.context.resolver_implementation_digest,
        ):
            raise _refuse(ResponseFailureCode.DEPENDENCIES_CHANGED)
        guard.check_active()
        paths = tuple(storage_root / proof.storage_key for proof in prepared.file_proofs)
        with retained_file_exclusion(storage_root, paths), Session(control) as db:
            with transaction_budget(
                db.connection(),
                timeout_ms=PUBLICATION_BUDGET_MS,
                lock_timeout_ms=CONTROL_LOCK_TIMEOUT_MS,
            ):
                publication = begin_retained_publication(
                    db, actor, prepared, storage_root=storage_root
                )
                db.execute(
                    select(Experiment.id)
                    .where(
                        Experiment.id == request.experiment_id,
                        Experiment.workspace_id == claim.workspace_id,
                    )
                    .with_for_update(read=True)
                ).scalar_one()
                published = publish_retained_scalar(db, publication, guard)
                publish_job_outcome(db, guard, published, actor)
                db.commit()
                committed = True
    finally:
        if not committed:
            try:
                abandon_scientific_reservation(
                    science, claim.workspace_id, reservation_id, storage_root=storage_root
                )
            except Exception:
                logger.warning(
                    "Reservation %s of job %s requires reconciliation",
                    reservation_id,
                    claim.job_id,
                    exc_info=True,
                )


def run_attempt(
    claim: JobClaim,
    *,
    stop: threading.Event,
    wall_deadline_monotonic: float,
    database_url: str = DATABASE_URL,
    storage_root: Path | None = None,
    max_retained_bytes: int = MAX_RETAINED_BYTES,
) -> None:
    """Prepare and publish one claimed response job.

    ``storage_root`` defaults to the configured upload directory.

    Raises:
        JobRefused: Nothing was published; ``code`` is a ``ResponseFailureCode``.
    """
    if monotonic() >= wall_deadline_monotonic:
        raise _refuse(ResponseFailureCode.DEADLINE_EXCEEDED)
    control = control_engine(database_url, f"fermplot-response-control:{claim.token}")
    science = control_engine(database_url, f"fermplot-response-science:{claim.token}")
    try:
        _compute(
            claim,
            control,
            science,
            storage_root=storage_root or resolve_upload_storage_dir(),
            max_retained_bytes=max_retained_bytes,
            stop=stop,
            wall_deadline_monotonic=wall_deadline_monotonic,
        )
    except JobRefused as refused:
        if refused.code not in _CODES:
            raise _refuse(ResponseFailureCode.INTERNAL_ERROR) from refused
        raise
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        raise _refuse(
            ResponseFailureCode.CAPABILITY_DISABLED
            if detail.get("code") == "capability_unavailable"
            else ResponseFailureCode.AUTHORITY_REVOKED
        ) from exc
    except CatalogueEpochChanged as exc:
        raise _refuse(ResponseFailureCode.CATALOGUE_CHANGED) from exc
    except RetainedStorageError as exc:
        logger.warning("Job %s refused by retained storage: %s", claim.job_id, exc)
        raise _refuse(
            ResponseFailureCode.STORAGE_REFUSED, refusal=exc.code, **exc.detail
        ) from exc
    except TransactionBudgetExceeded as exc:
        raise _refuse(ResponseFailureCode.BUSY_CONTENTION) from exc
    except DBAPIError as exc:
        if is_bounded_wait_error(exc):
            raise _refuse(ResponseFailureCode.BUSY_CONTENTION) from exc
        logger.exception("Job %s failed in the database", claim.job_id)
        raise _refuse(ResponseFailureCode.INTERNAL_ERROR) from exc
    except Exception as exc:
        logger.exception("Job %s failed", claim.job_id)
        raise _refuse(ResponseFailureCode.INTERNAL_ERROR) from exc
    finally:
        science.dispose()
        control.dispose()


def configured_policy() -> FamilyPolicy:
    """Return the response policy with the lease, heartbeat and deadlines the environment sets."""
    policy = FAMILY_POLICIES["response"]
    lease, heartbeat = policy.lease_seconds, policy.heartbeat_seconds
    sql, wall = policy.sql_deadline_seconds, policy.wall_deadline_seconds
    if lease is None or heartbeat is None or sql is None or wall is None:
        raise RuntimeError("The response policy needs a lease, a heartbeat and both deadlines")
    return replace(
        policy,
        lease_seconds=env_int(
            "RESPONSE_ATTEMPT_LEASE_SECONDS", default=lease, minimum=0, blank="default"
        ),
        heartbeat_seconds=env_float(
            "RESPONSE_HEARTBEAT_SECONDS", default=heartbeat, minimum=0, blank="default"
        ),
        sql_deadline_seconds=env_int(
            "RESPONSE_SQL_DEADLINE_SECONDS", default=sql, minimum=0, blank="default"
        ),
        wall_deadline_seconds=env_int(
            "RESPONSE_WALL_DEADLINE_SECONDS", default=wall, minimum=0, blank="default"
        ),
    )


def require_lease_outlasts_publication() -> None:
    """Refuse a lease that lapses while a publication holds the job row past one heartbeat.

    Raises:
        RuntimeError: When the lease is not longer than the publication lock bound plus
            one heartbeat interval.
    """
    policy = configured_policy()
    lease, heartbeat = policy.lease_seconds or 0, policy.heartbeat_seconds or 0
    publication = PUBLICATION_BUDGET_MS / 1000
    if not lease > publication + heartbeat:
        raise RuntimeError(
            f"RESPONSE_ATTEMPT_LEASE_SECONDS {lease} must be longer than the"
            f" {publication:g} s publication lock bound plus RESPONSE_HEARTBEAT_SECONDS"
            f" {heartbeat:g}"
        )


def _configure(kind: JobKind) -> JobKind:
    require_lease_outlasts_publication()
    return replace(
        kind,
        policy=configured_policy(),
        body=partial(
            run_attempt,
            storage_root=resolve_upload_storage_dir(),
            max_retained_bytes=env_int(
                "RESPONSE_MAX_RETAINED_BYTES", default=MAX_RETAINED_BYTES, minimum=0,
                blank="default",
            ),
        ),
    )


def _enabled() -> bool:
    return configured_capabilities()["responses"]


def _settled(db: Session, job: Job, code: str) -> None:
    stage_required_audit(
        db,
        ctx=AuditContext.from_worker(WORKER_ACTOR, job_id=job.id),
        action=AuditAction.UPDATE,
        target_type=TargetType.RESPONSE_JOB,
        target_id=str(job.id),
        before={"state": JobState.RUNNING, "attempt_count": job.attempt_count},
        after={
            "state": job.state,
            "attempt_count": job.attempt_count,
            "attempt_outcome": code,
            "failure_code": job.error_code,
            "failure_detail": job.error_detail,
            "control_revision": str(job.control_revision),
        },
        workspace_id=job.workspace_id,
    )


RESPONSE_KIND = register_kind(
    JobKind(
        name=RESPONSE_JOB_KIND,
        body=run_attempt,
        policy=FAMILY_POLICIES["response"],
        retryable=RESPONSE_TRANSIENT_FAILURES,
        slots_per_workspace=ACTIVE_LIMIT_PER_WORKSPACE,
        settled=_settled,
        poll_setting="RESPONSE_SUPERVISOR_POLL_SECONDS",
        enabled=_enabled,
        configure=_configure,
    )
)
