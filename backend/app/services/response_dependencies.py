"""Canonical numerical dependency identities for response admission and freshness."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from functools import cached_property
from uuid import UUID

from sqlalchemy import Row, RowMapping, Select, and_, case, func, select
from sqlalchemy.orm import Session

from app.core.digests import ASCII_COMPACT_FINITE, canonical_bytes, canonical_digest
from app.core.job_status import JOB_TERMINAL, JobState
from app.core.response_job_status import SYSTEM_ATTEMPT_INTERRUPTIONS
from app.models.domain import (
    AnalysisResult,
    Experiment,
    ExperimentResponseResult,
    ExperimentResponseSpecVersion,
    Job,
    PilotCatalogueRegistration,
    ResponseJob,
    ScientificInputManifest,
)
from app.models.experiments import experiment_allows_system_refresh
from app.schemas.balance_specs import ScientificSpecV2, spec_inputs
from app.schemas.catalogue_readiness import PilotCataloguePlan
from app.schemas.common import ClosedStrict, Digest, Revision
from app.schemas.experiment_responses import RESPONSE_SPEC, ResponseSpec
from app.schemas.prepared_study import FreshnessReason, JobStateName, PreparedResponse, PreparedSpec
from app.schemas.scientific_specs import MethodName
from app.services import retained_execution, scientific_methods
from app.services.pilot_catalogue_plans import (
    active_plan_registration,
    changed_plan_rows,
    current_schema,
    registered_plan,
)
from app.services.response_balance_inputs import (
    BalanceRunInputs,
    ResponsePlanAdmission,
    balance_approvals,
)
from app.services.response_implementations import response_implementation_digests
from app.services.response_input_digests import (
    ResponseCatalogue,
    ResponseInputDigests,
    balance_approval_digest,
    plan_approval_digest,
)
from app.services.scientific_balance import BALANCE_METHODS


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
            "implementation_digest": self.evaluator_implementation_digest,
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
    evaluator, resolver = response_implementation_digests(method)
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
        evaluator_implementation_digest=evaluator,
        resolver_implementation_digest=resolver,
    )


def prepared_refresh_plan(db: Session) -> PilotCatalogueRegistration | None:
    """Load the active plan identity and the document needed for response admission."""
    plan = active_plan_registration(db)
    if plan is not None and not current_schema(plan.plan):
        plan = None
    return plan


def prepared_refresh_dependencies(
    db: Session,
    workspace_id: UUID,
    experiment: Experiment,
    runs: Sequence[RowMapping],
    responses: Sequence[PreparedResponse],
    specs: dict[UUID, PreparedSpec],
    epoch: int,
    plan: PilotCatalogueRegistration | None,
    references: dict[UUID, Row[tuple[UUID, str, datetime | None]]],
) -> dict[tuple[UUID, UUID], ResponseDependencies]:
    """Identify the refresh jobs a prepared cohort can admit for the active plan."""
    if (
        not experiment_allows_system_refresh(experiment.status)
        or plan is None
        or changed_plan_rows(db, plan, epoch) is not None
    ):
        return {}
    result = {}
    admission = ResponsePlanAdmission(db, plan.plan)
    for response in responses:
        spec = specs[response.id]
        if admission.spec_refusal(spec.spec):
            continue
        for run in runs:
            reference = references.get(run["id"]) if run["membership"] == "reference" else None
            if run["archived"] or (reference is not None and reference.removed_at is not None):
                continue
            if admission.run_refusal(workspace_id, run["id"], spec.spec):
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
    workspace_id: UUID
    run_id: UUID
    spec_version: int
    method: str
    evaluator_implementation_digest: str
    resolver_implementation_digest: str | None
    run_data_revision: int
    catalogue_epoch: int
    plan_registration_id: UUID
    input_digests: ResponseInputDigests


@dataclass(frozen=True)
class CurrentCellInputs:
    """What one response cell would be computed against now."""

    spec_version_id: UUID | None
    spec_version: int | None
    method: str | None
    run_data_revision: int | None
    input_digests: ResponseInputDigests
    evaluator_implementation_digest: str = field(
        default_factory=lambda: scientific_methods.IMPLEMENTATION_DIGEST
    )
    resolver_implementation_digest: str = field(
        default_factory=lambda: retained_execution.RESOLVER_IMPLEMENTATION_DIGEST
    )


def consumed_dependencies(
    pointer: ExperimentResponseResult,
    resolver_implementation_digest: str | None,
    input_digests: ResponseInputDigests,
) -> ConsumedDependencies:
    """Return what a published pointer and its retained manifest say the result consumed."""
    return ConsumedDependencies(
        spec_version_id=pointer.spec_version_id,
        workspace_id=pointer.workspace_id,
        run_id=pointer.run_id,
        spec_version=pointer.spec_version,
        method=pointer.method,
        evaluator_implementation_digest=pointer.implementation_digest,
        resolver_implementation_digest=resolver_implementation_digest,
        run_data_revision=pointer.run_data_revision,
        catalogue_epoch=pointer.catalogue_epoch,
        plan_registration_id=pointer.plan_registration_id,
        input_digests=input_digests,
    )


class CurrentResponseDigests:
    """Recheck consumed inputs with caches scoped to one catalogue and plan read."""

    def __init__(self, db: Session, epoch: int, plan_id: UUID | None, plan: dict | None) -> None:
        self.db = db
        self.epoch = epoch
        self.plan_id = plan_id
        self.plan = plan
        self.specs: dict[UUID, tuple[ResponseSpec, UUID | None]] = {}
        self.balance = BalanceRunInputs(db)
        self.registrations: dict[UUID, PilotCataloguePlan] = {}
        self.catalogue_digests: dict[tuple[UUID, UUID], str] = {}
        self.approval_digests: dict[UUID, str | None] = {}

    @cached_property
    def catalogue(self) -> ResponseCatalogue:
        """Load unit definitions at most once per read, only across an epoch change."""
        return ResponseCatalogue.load(self.db)

    @cached_property
    def active(self) -> PilotCataloguePlan | None:
        """Load the current-schema approval document, even if its epoch is older."""
        return (
            PilotCataloguePlan.model_validate_json(canonical_bytes(self.plan, ASCII_COMPACT_FINITE))
            if self.plan is not None
            else None
        )

    def inputs(self, consumed: ConsumedDependencies) -> ResponseInputDigests:
        """Compute current content using the spec and catalogue scope the result consumed."""
        digests = consumed.input_digests
        if digests.catalogue is None:
            return ResponseInputDigests(None, None)
        spec_id, registration_id = consumed.spec_version_id, consumed.plan_registration_id
        same_plan = self.plan_id == registration_id
        same_catalogue = consumed.catalogue_epoch == self.epoch
        if same_plan and same_catalogue:
            return digests
        if spec_id not in self.specs:
            version = self.db.get_one(ExperimentResponseSpecVersion, spec_id)
            self.specs[spec_id] = (
                RESPONSE_SPEC.validate_python(version.spec),
                version.output_unit_id,
            )
        spec, output_unit_id = self.specs[spec_id]
        if isinstance(spec, ScientificSpecV2):
            fact_inputs, facts, species = self.balance.inputs(
                consumed.workspace_id, consumed.run_id, spec
            )
            metric_ids = {
                key: item.metric_id for key, item in (spec_inputs(spec) | fact_inputs).items()
            }
            catalogue, approval = digests.catalogue, digests.approval
            if not same_catalogue:
                original = self._registration(registration_id)
                catalogue = self.catalogue.balance_digest(
                    set(metric_ids.values()),
                    balance_approvals(
                        metric_ids, {item.metric_id: item for item in original.metrics}
                    ),
                    facts,
                    species,
                    spec.calculation.method,
                    output_unit_id,
                )
            if not same_plan:
                active = self.active
                approval = (
                    balance_approval_digest(
                        balance_approvals(
                            metric_ids, {item.metric_id: item for item in active.metrics}
                        )
                    )
                    if active is not None
                    else None
                )
            return ResponseInputDigests(catalogue, approval)
        catalogue = digests.catalogue
        if not same_catalogue:
            key = (spec_id, registration_id)
            if key not in self.catalogue_digests:
                approval = next(
                    item
                    for item in self._registration(registration_id).metrics
                    if item.metric_id == spec.input.metric_id
                )
                self.catalogue_digests[key] = self.catalogue.digest(spec, approval)
            catalogue = self.catalogue_digests[key]
        if same_plan:
            return ResponseInputDigests(catalogue, digests.approval)
        if spec_id not in self.approval_digests:
            active = self.active
            approval = (
                next(
                    (item for item in active.metrics if item.metric_id == spec.input.metric_id),
                    None,
                )
                if active
                else None
            )
            rate = (
                next(
                    (
                        pin
                        for pin in active.rate_units or ()
                        if pin.output_unit_id == spec.output.unit_id
                    ),
                    None,
                )
                if active
                else None
            )
            self.approval_digests[spec_id] = plan_approval_digest(spec, approval, rate)
        return ResponseInputDigests(catalogue, self.approval_digests[spec_id])

    def _registration(self, registration_id: UUID) -> PilotCataloguePlan:
        if registration_id not in self.registrations:
            self.registrations[registration_id] = registered_plan(
                self.db.get_one(PilotCatalogueRegistration, registration_id)
            )
        return self.registrations[registration_id]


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
    evaluator = current.evaluator_implementation_digest
    resolver = current.resolver_implementation_digest
    if current.method in BALANCE_METHODS:
        evaluator, resolver = response_implementation_digests(current.method)
    if consumed.method != current.method or consumed.evaluator_implementation_digest != evaluator:
        reasons.append("method_changed")
    if consumed.resolver_implementation_digest != resolver:
        reasons.append("resolver_changed")
    if consumed.run_data_revision != current.run_data_revision:
        reasons.append("run_changed")
    previous, now = consumed.input_digests, current.input_digests
    if previous.catalogue is None or previous.catalogue != now.catalogue:
        reasons.append("catalogue_changed")
    if previous.approval is not None and previous.approval != now.approval:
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


def published_response_dependencies() -> Select[
    tuple[ExperimentResponseResult, str | None, str | None, str | None]
]:
    """Select pointers with the resolver and content identities of their result."""
    pointer, manifest = ExperimentResponseResult, ScientificInputManifest
    return (
        select(
            pointer,
            manifest.context["resolver_implementation_digest"].astext.label("resolver"),
            AnalysisResult.catalogue_digest,
            AnalysisResult.plan_approval_digest,
        )
        .outerjoin(
            AnalysisResult,
            and_(
                AnalysisResult.id == pointer.analysis_result_id,
                AnalysisResult.analysis_run_id == pointer.analysis_run_id,
            ),
        )
        .outerjoin(
            manifest,
            and_(
                manifest.id == pointer.input_manifest_id,
                manifest.workspace_id == pointer.workspace_id,
                manifest.run_id == pointer.run_id,
            ),
        )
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
        (pointer.response_id, pointer.run_id): PublishedResult(
            analysis_result_id=pointer.analysis_result_id,
            consumed=consumed_dependencies(
                pointer, resolver, ResponseInputDigests(catalogue, approval)
            ),
        )
        for pointer, resolver, catalogue, approval in rows
    }
