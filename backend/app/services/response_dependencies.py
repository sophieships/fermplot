"""Canonical numerical dependency identities for response admission and freshness."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import Row, RowMapping, Select, and_, case, func, select
from sqlalchemy.orm import Session

from app.core.digests import ASCII_COMPACT_FINITE, canonical_digest
from app.core.job_status import JOB_TERMINAL, JobState
from app.core.response_job_status import SYSTEM_ATTEMPT_INTERRUPTIONS
from app.models.domain import (
    ActivePilotCataloguePlan,
    Experiment,
    ExperimentResponseResult,
    Job,
    PilotCatalogueRegistration,
    ResponseJob,
    ScientificInputManifest,
)
from app.models.experiments import experiment_allows_system_refresh
from app.schemas.common import ClosedStrict, Digest, Revision
from app.schemas.prepared_study import FreshnessReason, JobStateName, PreparedResponse, PreparedSpec
from app.schemas.scientific_specs import MethodName
from app.services import retained_execution, scientific_methods
from app.services.pilot_catalogue_plans import current_schema, plan_admission_refusal


@dataclass(frozen=True)
class MatchingResponseJob:
    """Latest matching operational state, with live jobs preferred over terminal history."""

    id: UUID
    state: JobStateName
    dependency_digest: str
    credential_kind: str
    error_code: str | None = None
    storage_refusal: str | None = None
    system_attempts: int = 0
    last_failed_job_id: UUID | None = None


def matching_response_jobs(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
    digests: list[str],
    *,
    for_system: bool = False,
    system_only: bool = False,
) -> dict[str, MatchingResponseJob]:
    """Resolve one bounded matching job per dependency identity without exposing authority."""
    subject = ResponseJob
    query = (
        select(subject.id, Job.state, subject.dependency_digest, Job.credential_kind)
        .join(Job, Job.id == subject.id)
        .where(
            subject.workspace_id == workspace_id,
            subject.experiment_id == experiment_id,
            subject.dependency_digest.in_(digests),
        )
        .distinct(subject.dependency_digest)
        .order_by(
            subject.dependency_digest,
            JOB_TERMINAL.sql(Job.state),
            Job.enqueue_order.desc(),
        )
    )
    system_job = Job.credential_kind == "system"
    if for_system:
        failed = system_job & (Job.state == JobState.FAILED)
        query = query.add_columns(
            Job.error_code,
            Job.error_detail["refusal"].astext.label("storage_refusal"),
            func.count()
            .filter(
                system_job,
                Job.error_code.is_(None) | Job.error_code.not_in(SYSTEM_ATTEMPT_INTERRUPTIONS),
            )
            .over(partition_by=subject.dependency_digest)
            .label("system_attempts"),
            func.first_value(case((failed, Job.id)))
            .over(
                partition_by=subject.dependency_digest,
                order_by=(~failed, Job.enqueue_order.desc()),
            )
            .label("last_failed_job_id"),
        )
    if system_only:
        query = query.where(system_job)
    return {
        row.dependency_digest: MatchingResponseJob(
            row.id,
            JobState(row.state).value,
            row.dependency_digest,
            row.credential_kind,
            row._mapping.get("error_code"),
            row._mapping.get("storage_refusal"),
            row._mapping.get("system_attempts", 0),
            row._mapping.get("last_failed_job_id"),
        )
        for row in db.execute(query)
    }


class ResponseDependencies(ClosedStrict):
    """All current inputs that can change a response execution's scientific result."""

    workspace_id: UUID
    experiment_id: UUID
    run_id: UUID
    response_id: UUID
    spec_version_id: UUID
    spec_digest: Digest
    method: MethodName
    run_data_revision: Revision
    catalogue_epoch: Revision
    plan_registration_id: UUID
    plan_digest: Digest
    evaluator_implementation_digest: Digest
    resolver_implementation_digest: Digest

    @property
    def digest(self) -> str:
        """Return the canonical identity shared by admission and prepared reads."""
        return canonical_digest(self.model_dump(mode="json"), ASCII_COMPACT_FINITE)

    def job_fields(self) -> dict:
        """Return immutable admission pins stored on a new response job."""
        return {
            "run_data_revision": int(self.run_data_revision),
            "catalogue_epoch": int(self.catalogue_epoch),
            "resolver_implementation_digest": self.resolver_implementation_digest,
            "dependency_digest": self.digest,
        }


def current_response_dependencies(
    *,
    workspace_id: UUID,
    experiment_id: UUID,
    run_id: UUID,
    response_id: UUID,
    spec_version_id: UUID,
    spec_digest: str,
    method: MethodName,
    run_data_revision: int,
    catalogue_epoch: int,
    plan_registration_id: UUID,
    plan_digest: str,
) -> ResponseDependencies:
    """Pin current numerical generations and both executing implementations."""
    return ResponseDependencies(
        workspace_id=workspace_id,
        experiment_id=experiment_id,
        run_id=run_id,
        response_id=response_id,
        spec_version_id=spec_version_id,
        spec_digest=spec_digest,
        method=method,
        run_data_revision=str(run_data_revision),
        catalogue_epoch=str(catalogue_epoch),
        plan_registration_id=plan_registration_id,
        plan_digest=plan_digest,
        evaluator_implementation_digest=scientific_methods.IMPLEMENTATION_DIGEST,
        resolver_implementation_digest=retained_execution.RESOLVER_IMPLEMENTATION_DIGEST,
    )


def prepared_refresh_plan(db: Session) -> Row[tuple[UUID, str, int, JsonValue]] | None:
    """Load the active plan identity and the document needed for response admission."""
    plan = db.execute(
        select(
            PilotCatalogueRegistration.id,
            PilotCatalogueRegistration.plan_digest,
            PilotCatalogueRegistration.catalogue_epoch,
            PilotCatalogueRegistration.plan,
        )
        .join(
            ActivePilotCataloguePlan,
            ActivePilotCataloguePlan.registration_id == PilotCatalogueRegistration.id,
        )
        .where(ActivePilotCataloguePlan.id == 1)
    ).first()
    if plan is not None and not current_schema(plan.plan):
        plan = None
    return plan


def prepared_refresh_dependencies(
    workspace_id: UUID,
    experiment: Experiment,
    runs: Sequence[RowMapping],
    responses: Sequence[PreparedResponse],
    specs: dict[UUID, PreparedSpec],
    epoch: int,
    plan: Row[tuple[UUID, str, int, JsonValue]] | None,
    references: dict[UUID, Row[tuple[UUID, str, datetime | None]]],
) -> dict[tuple[UUID, UUID], ResponseDependencies]:
    """Identify the refresh jobs a prepared cohort can admit for the active plan."""
    if (
        not experiment_allows_system_refresh(experiment.status)
        or plan is None
        or plan.catalogue_epoch != epoch
    ):
        return {}
    result = {}
    for response in responses:
        spec = specs[response.id]
        if (
            plan_admission_refusal(
                plan.plan,
                spec=spec.spec,
            )
            is not None
        ):
            continue
        for run in runs:
            reference = references.get(run["id"]) if run["membership"] == "reference" else None
            if run["archived"] or (reference is not None and reference.removed_at is not None):
                continue
            result[run["id"], response.id] = current_response_dependencies(
                workspace_id=workspace_id,
                experiment_id=experiment.id,
                run_id=run["id"],
                response_id=response.id,
                spec_version_id=spec.id,
                spec_digest=spec.spec_digest,
                method=spec.spec.calculation.method,
                run_data_revision=run["data_revision"],
                catalogue_epoch=epoch,
                plan_registration_id=plan.id,
                plan_digest=plan.plan_digest,
            )
    return result


@dataclass(frozen=True)
class ConsumedDependencies:
    """The numerical identities one retained result was computed against."""

    spec_version_id: UUID
    spec_version: int
    method: str
    evaluator_implementation_digest: str
    resolver_implementation_digest: str | None
    run_data_revision: int
    catalogue_epoch: int
    plan_registration_id: UUID
    plan_digest: str


@dataclass(frozen=True)
class CurrentCellInputs:
    """What one response cell would be computed against now."""

    spec_version_id: UUID | None
    spec_version: int | None
    method: str | None
    run_data_revision: int | None
    catalogue_epoch: int
    plan_registration_id: UUID | None
    plan_digest: str | None
    evaluator_implementation_digest: str = field(
        default_factory=lambda: scientific_methods.IMPLEMENTATION_DIGEST
    )
    resolver_implementation_digest: str = field(
        default_factory=lambda: retained_execution.RESOLVER_IMPLEMENTATION_DIGEST
    )


def consumed_dependencies(
    pointer: ExperimentResponseResult, resolver_implementation_digest: str | None
) -> ConsumedDependencies:
    """Return what a published pointer and its retained manifest say the result consumed."""
    return ConsumedDependencies(
        spec_version_id=pointer.spec_version_id,
        spec_version=pointer.spec_version,
        method=pointer.method,
        evaluator_implementation_digest=pointer.implementation_digest,
        resolver_implementation_digest=resolver_implementation_digest,
        run_data_revision=pointer.run_data_revision,
        catalogue_epoch=pointer.catalogue_epoch,
        plan_registration_id=pointer.plan_registration_id,
        plan_digest=pointer.plan_digest,
    )


def stale_reasons(
    consumed: ConsumedDependencies, current: CurrentCellInputs
) -> list[FreshnessReason]:
    """Decide whether a response cell's result is fresh; no reason means it is.

    The study matrix, the response history and every saved table or KPI judge a cell
    here, so a cell is never stale in one place and current in the other.
    """
    reasons: list[FreshnessReason] = []
    if (
        consumed.spec_version_id != current.spec_version_id
        or consumed.spec_version != current.spec_version
    ):
        reasons.append("spec_changed")
    if (
        consumed.method != current.method
        or consumed.evaluator_implementation_digest != current.evaluator_implementation_digest
    ):
        reasons.append("method_changed")
    if consumed.resolver_implementation_digest != current.resolver_implementation_digest:
        reasons.append("resolver_changed")
    if consumed.run_data_revision != current.run_data_revision:
        reasons.append("run_changed")
    if consumed.catalogue_epoch != current.catalogue_epoch:
        reasons.append("catalogue_changed")
    if (
        consumed.plan_registration_id != current.plan_registration_id
        or consumed.plan_digest != current.plan_digest
    ):
        reasons.append("plan_changed")
    return reasons


def system_result_is_stale(consumed: ConsumedDependencies, current: CurrentCellInputs) -> bool:
    """Select stale existing results whose response definition has not changed."""
    reasons = stale_reasons(consumed, current)
    return bool(reasons) and "spec_changed" not in reasons


@dataclass(frozen=True)
class PublishedResult:
    """The result a cell's pointer names now, and what that result consumed."""

    analysis_result_id: UUID
    consumed: ConsumedDependencies


def published_response_dependencies() -> Select[tuple[ExperimentResponseResult, str | None]]:
    """Select pointers with the resolver identity retained in their input manifest."""
    pointer, manifest = ExperimentResponseResult, ScientificInputManifest
    return select(
        pointer,
        manifest.context["resolver_implementation_digest"].astext.label("resolver"),
    ).outerjoin(
        manifest,
        and_(
            manifest.id == pointer.input_manifest_id,
            manifest.workspace_id == pointer.workspace_id,
            manifest.run_id == pointer.run_id,
        ),
    )


def published_results(
    db: Session, workspace_id: UUID, response_ids: Collection[UUID], run_ids: Collection[UUID]
) -> dict[tuple[UUID, UUID], PublishedResult]:
    """Read the current pointer of every named response and run, keyed by that pair."""
    pointer = ExperimentResponseResult
    rows = db.execute(
        published_response_dependencies().where(
            pointer.workspace_id == workspace_id,
            pointer.response_id.in_(response_ids),
            pointer.run_id.in_(run_ids),
        )
    )
    return {
        (row[0].response_id, row[0].run_id): PublishedResult(
            analysis_result_id=row[0].analysis_result_id,
            consumed=consumed_dependencies(row[0], row.resolver),
        )
        for row in rows
    }
