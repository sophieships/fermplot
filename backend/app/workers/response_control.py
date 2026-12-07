"""Scalar response computation as a job kind: its body and its audit.

The body rechecks the initiating credential and the pinned method, plan, version and
dependencies, reserves retained storage, and prepares the execution in a read-only
scientific snapshot whose backend it registers on the job so the reaper can end it. It
publishes through the fence in ``response_publication``.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import replace
from functools import partial
from pathlib import Path
from time import monotonic
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import Engine, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.attempt_policies import FAMILY_POLICIES
from app.core.authorization import (
    assert_live_response_authority,
)
from app.core.capabilities import configured_capabilities, require_capability_enabled
from app.core.digests import ASCII_COMPACT_FINITE, canonical_bytes
from app.core.env import env_int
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
    ExperimentResponseSpecVersion,
    Job,
    ResponseJob,
    Run,
    TargetType,
)
from app.schemas.auth import Principal
from app.schemas.experiment_responses import RESPONSE_SPEC, ResponseSpec
from app.schemas.scientific_specs import ScientificSpecV1
from app.services.audit import stage_required_audit
from app.services.audit_context import AuditContext
from app.services.initiating_authority import initiating_actor
from app.services.pilot_catalogue_plans import active_plan
from app.services.response_implementations import response_implementation_digests
from app.services.response_spec_versions import latest_spec_version
from app.services.retained_balance_preparation import prepare_retained_balance
from app.services.retained_execution import prepare_retained_scalar
from app.services.retained_publication import (
    begin_retained_publication,
    publish_retained_execution,
)
from app.services.retained_reservation import ScalarReservation
from app.services.retained_storage import (
    MAX_RETAINED_BYTES,
    RetainedStorageError,
    abandon_scientific_reservation,
    retained_file_exclusion,
)
from app.services.scientific_admission import ACTIVE_LIMIT_PER_WORKSPACE
from app.services.scientific_catalog import CatalogueEpochChanged, read_catalog_epoch
from app.services.upload_storage import resolve_upload_storage_dir
from app.workers.attempt_updates import (
    CONTROL_LOCK_TIMEOUT_MS,
    bound_control_session,
    control_engine,
)
from app.workers.job_kinds import JobKind, register_kind
from app.workers.job_queue import JobClaim, JobRefused
from app.workers.response_policy import (
    PUBLICATION_BUDGET_MS,
    configured_policy,
    require_lease_outlasts_publication,
)
from app.workers.response_publication import (
    ResponseGuard,
    ResponseRequest,
    publish_job_outcome,
)

logger = logging.getLogger(__name__)
WORKER_ACTOR = "job-worker"
_CODES = frozenset(ResponseFailureCode)


def _refuse(code: ResponseFailureCode | JobRefusal, **detail: object) -> JobRefused:
    return JobRefused(code, dict(detail) if detail else None)


def _resolve(
    control: Engine, claim: JobClaim
) -> tuple[
    ResponseRequest,
    Principal,
    AuditContext,
    ResponseSpec,
    UUID,
    tuple[int | None, int | None, str | None] | None,
]:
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
        assert_live_response_authority(db, actor)
        require_capability_enabled("responses")
        evaluator, resolver = response_implementation_digests(subject.method)
        if subject.implementation_digest != evaluator or (
            subject.resolver_implementation_digest is not None
            and subject.resolver_implementation_digest != resolver
        ):
            raise _refuse(ResponseFailureCode.IMPLEMENTATION_CHANGED)
        if subject.dependency_digest is not None and (
            db.scalar(
                select(Run.data_revision).where(
                    Run.id == subject.run_id,
                    Run.workspace_id == subject.workspace_id,
                )
            )
            != subject.run_data_revision
            or read_catalog_epoch(db) != subject.catalogue_epoch
        ):
            raise _refuse(ResponseFailureCode.DEPENDENCIES_CHANGED)
        plan = active_plan(db)
        if plan is None or plan.registration.id != subject.plan_registration_id:
            raise _refuse(ResponseFailureCode.PLAN_CHANGED)
        version = db.get(ExperimentResponseSpecVersion, subject.spec_version_id)
        if version is None or latest_spec_version(db, subject.response_id).id != version.id:
            raise _refuse(ResponseFailureCode.SPEC_VERSION_STALE)
        spec = RESPONSE_SPEC.validate_json(canonical_bytes(version.spec, ASCII_COMPACT_FINITE))
        request = ResponseRequest(
            experiment_id=subject.experiment_id,
            run_id=subject.run_id,
            response_id=subject.response_id,
            spec_version_id=subject.spec_version_id,
        )
        dependencies = (
            (
                subject.run_data_revision,
                subject.catalogue_epoch,
                subject.resolver_implementation_digest,
            )
            if subject.dependency_digest is not None
            else None
        )
        registration_id = plan.registration.id
        audit = AuditContext.from_job(actor, job)
        db.rollback()
    return request, actor, audit, spec, registration_id, dependencies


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
    request, actor, audit, spec, registration_id, dependencies = _resolve(control, claim)
    guard = ResponseGuard(
        control, claim, request, stop=stop, wall_deadline_monotonic=wall_deadline_monotonic
    )
    guard.check_active()
    reservation = ScalarReservation(claim.job_id, claim.token, max_retained_bytes)
    committed = False
    try:
        try:
            prepared = (
                prepare_retained_scalar(
                    science,
                    actor,
                    request.run_id,
                    spec,
                    reservation,
                    guard,
                    catalogue_plan=registration_id,
                    spec_version_id=request.spec_version_id,
                    storage_root=storage_root,
                )
                if isinstance(spec, ScientificSpecV1)
                else prepare_retained_balance(
                    science,
                    actor,
                    request.run_id,
                    request.spec_version_id,
                    reservation,
                    guard,
                    catalogue_plan=registration_id,
                    storage_root=storage_root,
                )
            )
        except DBAPIError as exc:
            if guard.ended_at_sql_deadline(exc):
                raise _refuse(ResponseFailureCode.SQL_DEADLINE_EXCEEDED) from exc
            raise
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
                published = publish_retained_execution(db, publication, guard, audit=audit)
                publish_job_outcome(db, guard, published, actor, audit)
                db.commit()
                committed = True
    finally:
        if not committed and reservation.reservation_id is not None:
            try:
                abandon_scientific_reservation(
                    science,
                    claim.workspace_id,
                    reservation.reservation_id,
                    storage_root=storage_root,
                )
            except Exception:
                logger.warning(
                    "Reservation %s of job %s requires reconciliation",
                    reservation.reservation_id,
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
        raise _refuse(ResponseFailureCode.STORAGE_REFUSED, refusal=exc.code, **exc.detail) from exc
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


def _configure(kind: JobKind) -> JobKind:
    require_lease_outlasts_publication()
    return replace(
        kind,
        policy=configured_policy(),
        body=partial(
            run_attempt,
            storage_root=resolve_upload_storage_dir(),
            max_retained_bytes=env_int(
                "RESPONSE_MAX_RETAINED_BYTES",
                default=MAX_RETAINED_BYTES,
                minimum=0,
                blank="default",
            ),
        ),
    )


def _enabled() -> bool:
    return configured_capabilities()["responses"]


def _settled(db: Session, job: Job, code: str) -> None:
    stage_required_audit(
        db,
        ctx=AuditContext.from_job(WORKER_ACTOR, job),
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
        poll_setting="RESPONSE_JOB_POLL_SECONDS",
        enabled=_enabled,
        configure=_configure,
    )
)
