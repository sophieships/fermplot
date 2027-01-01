"""The publication fence of a claimed response job and what its publication records.

Publication is one transaction that locks the response, the claimed job, its subject row,
the run's current pointer and the active plan, installs the execution, advances the
pointer when this job is newer, and ends the job ``succeeded``. A claim whose lease was
lost or ran out, or whose job was cancelled, publishes nothing.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import Engine, and_, select
from sqlalchemy.orm import Session

from app.auth import assert_live_response_authority
from app.core.clock import database_now
from app.core.digests import ASCII_COMPACT_FINITE, canonical_bytes
from app.core.job_status import JobState
from app.core.release import running_release
from app.core.response_job_status import ResponseFailureCode
from app.core.run_status import ARCHIVED_RUN_STATUS
from app.models.domain import (
    AnalysisResult,
    AuditAction,
    Experiment,
    ExperimentReferenceRun,
    ExperimentResponseDefinition,
    ExperimentResponseResult,
    ExperimentResponseSpecVersion,
    ExperimentResponseValueChange,
    Job,
    ResponseJob,
    Run,
    RunQuantity,
    ScientificInputManifest,
    TargetType,
    experiment_editable,
)
from app.models.experiments import experiment_allows_system_refresh
from app.schemas.auth import Principal
from app.schemas.prepared_study import FreshnessReason
from app.schemas.retained_balance_results import RetainedBalanceResult
from app.schemas.retained_inputs import RetainedScalarResult, ValueChangeCause
from app.services.analysis_conventions import current_analysis_convention
from app.services.audit import stage_required_audit
from app.services.audit_context import AuditContext
from app.services.pilot_plan_selection import active_plan
from app.services.response_dependencies import (
    CurrentCellInputs,
    consumed_dependencies,
    stale_reasons,
)
from app.services.response_input_digests import ResponseInputDigests
from app.services.response_spec_versions import latest_spec_version
from app.services.result_values import same_value
from app.services.retained_publication import PublishedRetainedExecution
from app.workers import job_queue
from app.workers.job_backends import ClaimGuard
from app.workers.job_queue import JobClaim, JobRefused

BACKEND_APPLICATION_PREFIX = "fermplot-response"

_CHANGE_CAUSE: dict[FreshnessReason, ValueChangeCause] = {
    "method_changed": "release",
    "resolver_changed": "release",
    "catalogue_changed": "catalogue",
    "plan_changed": "plan",
    "run_changed": "data",
}


@dataclass(frozen=True)
class ResponseRequest:
    """The immutable subject row of the claimed job, read once before the work."""

    experiment_id: UUID | None
    run_id: UUID
    response_id: UUID
    spec_version_id: UUID


class ResponseGuard(ClaimGuard):
    """The fence the retained-execution service calls at every checkpoint.

    ``fence_publication`` locks response, job, subject, pointer and active plan after the
    caller's experiment and run locks, and refuses a claim that may no longer publish.
    """

    def __init__(
        self,
        control: Engine,
        claim: JobClaim,
        request: ResponseRequest,
        *,
        stop: threading.Event,
        wall_deadline_monotonic: float,
    ) -> None:
        super().__init__(
            control,
            claim,
            stop=stop,
            wall_deadline_monotonic=wall_deadline_monotonic,
            application_prefix=BACKEND_APPLICATION_PREFIX,
        )
        self.request = request
        self.job: Job | None = None
        self.subject: ResponseJob | RunQuantity | None = None
        self.pointer: ExperimentResponseResult | None = None
        self.member = False
        self.experiment_status: str

    def fence_publication(self, db: Session) -> None:
        """Lock response, job, subject, pointer and plan; refuse a claim that may not publish.

        Raises:
            JobRefused: The response was retired or revised, the plan changed, or the
                claim lost its lease, ran out of it or was cancelled.
        """
        self.check_active()
        request, workspace_id = self.request, self.claim.workspace_id
        if request.experiment_id is None:
            self.job = job_queue.publishable(db, self.claim)
            self.subject = db.scalars(
                select(RunQuantity)
                .where(
                    RunQuantity.id == self.claim.job_id, RunQuantity.workspace_id == workspace_id
                )
                .with_for_update()
            ).one()
            if self.subject.closed_at is not None:
                raise JobRefused(ResponseFailureCode.SPEC_VERSION_STALE)
            run = db.get_one(Run, request.run_id)
            if (
                run.status == ARCHIVED_RUN_STATUS
                or run.data_revision != self.subject.run_data_revision
                or (
                    self.subject.spec["schema_version"] == 2
                    and current_analysis_convention(db).document_digest
                    != self.job.payload["convention_digest"]
                )
            ):
                raise JobRefused(ResponseFailureCode.DEPENDENCIES_CHANGED)
        else:
            definition = db.execute(
                select(ExperimentResponseDefinition)
                .where(
                    ExperimentResponseDefinition.id == request.response_id,
                    ExperimentResponseDefinition.workspace_id == workspace_id,
                )
                .with_for_update(read=True)
            ).scalar_one_or_none()
            if definition is None or definition.retired_at is not None:
                raise JobRefused(ResponseFailureCode.RESPONSE_RETIRED)
            if latest_spec_version(db, request.response_id).id != request.spec_version_id:
                raise JobRefused(ResponseFailureCode.SPEC_VERSION_STALE)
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
            self.experiment_status, self.member = _response_run_state(db, self.subject)
        plan = active_plan(db, lock=True)
        if plan is None or plan.registration.id != self.subject.plan_registration_id:
            raise JobRefused(ResponseFailureCode.PLAN_CHANGED)


def _response_run_state(db: Session, job: ResponseJob) -> tuple[str, bool]:
    """Read experiment status and live run membership for publication."""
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
    status = db.execute(
        select(Experiment.status).where(
            Experiment.id == job.experiment_id,
            Experiment.workspace_id == job.workspace_id,
        )
    ).scalar_one()
    member = run.status != ARCHIVED_RUN_STATUS and (
        run.experiment_id == job.experiment_id or referenced
    )
    return status, member


def _record_value_change(
    db: Session,
    pointer: ExperimentResponseResult,
    subject: ResponseJob,
    published: PublishedRetainedExecution,
) -> None:
    if pointer.spec_version_id != subject.spec_version_id:
        return
    manifest = ScientificInputManifest
    scalar, resolver, catalogue, approval = db.execute(
        select(
            AnalysisResult.scalar_outputs,
            manifest.context["resolver_implementation_digest"].astext,
            AnalysisResult.catalogue_digest,
            AnalysisResult.plan_approval_digest,
        )
        .join_from(
            AnalysisResult,
            manifest,
            and_(
                manifest.id == pointer.input_manifest_id,
                manifest.workspace_id == pointer.workspace_id,
            ),
        )
        .where(AnalysisResult.id == pointer.analysis_result_id)
    ).one()
    result_schema = (
        RetainedBalanceResult
        if isinstance(published.scalar, RetainedBalanceResult)
        else RetainedScalarResult
    )
    previous = result_schema.model_validate_json(canonical_bytes(scalar, ASCII_COMPACT_FINITE))
    if same_value(previous, published.scalar):
        return
    reasons = stale_reasons(
        consumed_dependencies(pointer, resolver, ResponseInputDigests(catalogue, approval)),
        CurrentCellInputs(
            spec_version_id=subject.spec_version_id,
            spec_version=pointer.spec_version,
            method=subject.method,
            run_data_revision=int(published.run_revision),
            input_digests=published.input_digests,
            evaluator_implementation_digest=published.scalar.implementation_digest,
            resolver_implementation_digest=published.resolver_implementation_digest,
        ),
    )
    causes = list(dict.fromkeys(_CHANGE_CAUSE[reason] for reason in reasons))
    if not causes:
        raise ValueError("Retained response value changed without a changed input pin")
    db.add(
        ExperimentResponseValueChange(
            workspace_id=pointer.workspace_id,
            experiment_id=pointer.experiment_id,
            response_id=pointer.response_id,
            run_id=pointer.run_id,
            previous_job_id=pointer.job_id,
            previous_result_id=pointer.analysis_result_id,
            new_job_id=subject.id,
            new_result_id=published.result_id,
            previous_outcome=previous.outcome,
            previous_value=previous.value,
            previous_reason=previous.reason,
            new_outcome=published.scalar.outcome,
            new_value=published.scalar.value,
            new_reason=published.scalar.reason,
            causes=causes,
            release=running_release(),
        )
    )


def _advance_pointer(
    db: Session,
    guard: ResponseGuard,
    job: Job,
    subject: ResponseJob,
    published: PublishedRetainedExecution,
) -> bool:
    pointer = guard.pointer
    allowed = (
        experiment_allows_system_refresh(guard.experiment_status)
        if job.credential_kind == "system"
        else experiment_editable(guard.experiment_status)
    )
    if not (published.generation_matches and guard.member and allowed):
        return False
    version = db.get_one(ExperimentResponseSpecVersion, subject.spec_version_id)
    if pointer is not None:
        previous_order, previous_dependencies = db.execute(
            select(Job.enqueue_order, ResponseJob.dependency_digest)
            .join(ResponseJob, ResponseJob.id == Job.id)
            .where(Job.id == pointer.job_id)
        ).one()
        if not (
            (
                job.enqueue_order >= previous_order
                or subject.dependency_digest != previous_dependencies
            )
            and version.version >= pointer.spec_version
            and int(published.run_revision) >= pointer.run_data_revision
            and published.catalog_epoch >= pointer.catalogue_epoch
        ):
            return False
        _record_value_change(db, pointer, subject, published)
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
    db: Session,
    guard: ResponseGuard,
    published: PublishedRetainedExecution,
    actor: Principal,
    audit: AuditContext,
) -> bool:
    """Record the result on the rows the fence holds and end the job ``succeeded``.

    Returns whether the run's current pointer advanced. Runs after
    ``guard.fence_publication`` in the same transaction and takes no new row locks.

    Raises:
        JobRefused: The fence did not run or the claim may no longer publish.
        HTTPException: The initiating actor no longer has response authority.
    """
    job, subject = guard.job, guard.subject
    if job is None or subject is None:
        raise JobRefused(ResponseFailureCode.FENCE_MISSING)
    advanced = isinstance(subject, RunQuantity) or _advance_pointer(
        db, guard, job, subject, published
    )
    subject.analysis_run_id = published.execution_id
    subject.analysis_result_id = published.result_id
    db.flush()
    if job_queue.finish(db, guard.claim, JobState.SUCCEEDED) is None:
        raise JobRefused(ResponseFailureCode.PUBLICATION_FENCE_FAILED)
    stage_required_audit(
        db,
        ctx=audit,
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
    assert_live_response_authority(db, actor)
    return advanced
