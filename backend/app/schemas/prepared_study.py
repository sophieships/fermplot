"""Closed detached study context and retained response projections."""

from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal, Self, TypedDict
from uuid import UUID

from pydantic import (
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    TypeAdapter,
    field_validator,
    model_serializer,
    model_validator,
)

from app.core.response_job_status import ResponseFailureCode
from app.core.response_objective import ResponseObjective
from app.core.study_limits import PLANNING_LIMITS, RESPONSE_DEFINITIONS
from app.schemas.analysis_choice_records import RegisteredChoiceKey
from app.schemas.choice_coverage import NotAChoice
from app.schemas.common import (
    Closed,
    ClosedStrict,
    Digest,
    ResponseModel,
    Revision,
    SerializedFields,
    allow_omitted_response_fields,
)
from app.schemas.experiment_design import ConditionKindInput, DesignRoleInput, ReplicateKindInput
from app.schemas.experiment_responses import ResponseSpec
from app.schemas.rate_interval import RateInterval
from app.schemas.retained_balance_results import BalanceResultReason, RetainedResponseResult
from app.schemas.retained_inputs import (
    ResolverReason,
    ResponseValueChange,
    RetainedRateContext,
    RetainedUnit,
    RetainedWindow,
    ScalarCensoringBounds,
)
from app.schemas.scientific_specs import MethodName, SpecOutput

SampleRole = Literal["treatment", "control", "blank", "unclassified"]
Freshness = Literal["current", "stale", "uncomputed", "unavailable"]
UnavailableReason = Literal["retained_payload_unavailable", "method_not_runnable"]
FreshnessReason = Literal[
    "spec_changed",
    "method_changed",
    "resolver_changed",
    "run_changed",
    "catalogue_changed",
    "plan_changed",
]


class MatrixContextSort(Closed):
    """Order runs by one declared textual context column."""

    kind: Annotated[
        Literal["run_name", "sample_role", "block"],
        NotAChoice("KPI requests refuse matrix controls."),
    ]
    direction: Annotated[Literal["asc", "desc"], NotAChoice("KPI requests refuse matrix controls.")]


class MatrixFactorSort(Closed):
    """Order one immutable factor column in the selected condition source."""

    kind: Annotated[Literal["factor"], NotAChoice("KPI requests refuse matrix controls.")]
    factor_version_id: Annotated[UUID, NotAChoice("KPI requests refuse matrix controls.")]
    direction: Annotated[Literal["asc", "desc"], NotAChoice("KPI requests refuse matrix controls.")]


class MatrixResponseSort(Closed):
    """Order one selected response's current finite values."""

    kind: Annotated[Literal["response"], NotAChoice("KPI requests refuse matrix controls.")]
    response_id: Annotated[UUID, NotAChoice("KPI requests refuse matrix controls.")]
    direction: Annotated[Literal["asc", "desc"], NotAChoice("KPI requests refuse matrix controls.")]


MatrixSort = Annotated[
    MatrixContextSort | MatrixFactorSort | MatrixResponseSort, Field(discriminator="kind")
]


class MatrixNumericPredicate(Closed):
    """Compare one numeric column with a bounded finite decimal threshold."""

    operator: Annotated[
        Literal["lt", "lte", "eq", "gte", "gt"], NotAChoice("KPI requests refuse matrix controls.")
    ]
    value: Annotated[str, NotAChoice("KPI requests refuse matrix controls.")] = Field(
        min_length=1,
        max_length=128,
        strict=True,
        pattern=r"^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$",
    )

    @field_validator("value")
    @classmethod
    def finite_decimal(cls, value: str) -> str:
        """Reject non-finite or unsupported decimal exponents."""
        try:
            finite = Decimal(value).is_finite()
        except InvalidOperation as exc:
            raise ValueError("Threshold must be a finite decimal") from exc
        if not finite:
            raise ValueError("Threshold must be a finite decimal")
        return value


class MatrixFactorPredicate(MatrixNumericPredicate):
    """Filter one immutable numeric factor column."""

    kind: Annotated[Literal["factor"], NotAChoice("KPI requests refuse matrix controls.")]
    factor_version_id: Annotated[UUID, NotAChoice("KPI requests refuse matrix controls.")]


class MatrixResponsePredicate(MatrixNumericPredicate):
    """Filter one selected response's current finite values."""

    kind: Annotated[Literal["response"], NotAChoice("KPI requests refuse matrix controls.")]
    response_id: Annotated[UUID, NotAChoice("KPI requests refuse matrix controls.")]


MatrixValueFilter = Annotated[
    MatrixFactorPredicate | MatrixResponsePredicate, Field(discriminator="kind")
]
MATRIX_CONTROL_FIELDS = (
    "factor_version_ids",
    "condition_kind",
    "sort",
    "group_by",
    "value_filter",
)


class MatrixControls(Closed):
    """Typed table controls whose absence stays absent in immutable older payloads."""

    model_config = ConfigDict(
        json_schema_extra=allow_omitted_response_fields(*MATRIX_CONTROL_FIELDS)
    )

    factor_version_ids: Annotated[
        list[UUID] | None, NotAChoice("KPI requests refuse matrix controls.")
    ] = None
    condition_kind: Annotated[
        ConditionKindInput | None, NotAChoice("KPI requests refuse matrix controls.")
    ] = None
    sort: MatrixSort | None = None
    group_by: Annotated[
        Literal["treatment"] | None, NotAChoice("KPI requests refuse matrix controls.")
    ] = None
    value_filter: MatrixValueFilter | None = None

    @model_validator(mode="after")
    def valid_matrix_controls(self) -> Self:
        """Require a factor source and reject competing or duplicate selectors."""
        if self.factor_version_ids is not None:
            if len(self.factor_version_ids) != len(set(self.factor_version_ids)):
                raise ValueError("Factor version identities must be unique")
        uses_factor = (
            self.factor_version_ids is not None
            or self.group_by is not None
            or isinstance(self.sort, MatrixFactorSort)
            or isinstance(self.value_filter, MatrixFactorPredicate)
        )
        if uses_factor and self.condition_kind is None:
            raise ValueError("Factor controls require an explicit condition kind")
        if self.sort is not None and (
            getattr(self, "sort_response_id", None) is not None
            or getattr(self, "direction", "asc") != "asc"
        ):
            raise ValueError("Typed and historical sorting cannot be combined")
        return self

    @model_serializer(mode="wrap")
    def preserve_matrix_control_presence(
        self, handler: SerializerFunctionWrapHandler
    ) -> SerializedFields:
        """Preserve historical selection and artifact query serialization."""
        value = handler(self)
        for field in MATRIX_CONTROL_FIELDS:
            if field not in self.model_fields_set:
                value.pop(field, None)
        return value


class _MatrixQueryControls(TypedDict):
    factor_version_ids: list[UUID] | None
    condition_kind: ConditionKindInput | None
    sort: MatrixSort | None
    group_by: Literal["treatment"] | None
    value_filter: MatrixValueFilter | None


def matrix_query_controls(
    *,
    factor_version_ids: str | None,
    condition_kind: ConditionKindInput | None,
    sort: str | None,
    group_by: Literal["treatment"] | None,
    value_filter: str | None,
) -> _MatrixQueryControls:
    """Decode bounded JSON GET controls into the same types used by native queries."""
    return {
        "factor_version_ids": (
            TypeAdapter(list[UUID]).validate_json(factor_version_ids)
            if factor_version_ids is not None
            else None
        ),
        "condition_kind": condition_kind,
        "sort": TypeAdapter(MatrixSort).validate_json(sort) if sort is not None else None,
        "group_by": group_by,
        "value_filter": (
            TypeAdapter(MatrixValueFilter).validate_json(value_filter)
            if value_filter is not None
            else None
        ),
    }


class PreparedSelection(MatrixControls, ClosedStrict, ResponseModel):
    """Resolve a complete cohort before paging, with explicit reference opt-in."""

    run_ids: list[UUID] | None = Field(
        None,
        min_length=1,
        max_length=PLANNING_LIMITS["home_runs"] + PLANNING_LIMITS["reference_runs"],
    )
    reference_run_ids: list[UUID] = Field(
        default_factory=list, max_length=PLANNING_LIMITS["reference_runs"]
    )
    response_ids: list[UUID] | None = Field(None, min_length=1, max_length=RESPONSE_DEFINITIONS)
    limit: int = Field(50, ge=1, le=200)
    offset: int = Field(0, ge=0)
    sort_response_id: UUID | None = None
    direction: Literal["asc", "desc"] = "asc"

    @model_validator(mode="after")
    def unique_selections(self) -> Self:
        """Reject duplicate selection identities before resolving visibility."""
        for values in (self.run_ids, self.reference_run_ids, self.response_ids):
            if values is not None and len(values) != len(set(values)):
                raise ValueError("Selection identities must be unique")
        return self


class PreparedSpec(ClosedStrict):
    """One immutable numerical definition, shared by columns and retained cells."""

    id: UUID
    response_id: UUID
    version: int
    spec_digest: Digest
    spec: ResponseSpec


class PreparedResponse(ClosedStrict):
    """Current response presentation and the exact active numerical version."""

    id: UUID
    label: str
    position: int
    objective: ResponseObjective
    target_value: str | None
    range_low: str | None
    range_high: str | None
    is_primary: bool
    spec_version_id: UUID


class PreparedCondition(ClosedStrict):
    """A planned or recorded assignment with its consumed immutable factor label."""

    id: UUID
    factor_id: UUID
    factor_version_id: UUID
    binding_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)
    factor_name: str
    kind: ConditionKindInput
    value_numeric: str | None
    value_categorical: str | None
    unit_id: UUID | None
    dimensionless: bool
    provenance: str | None
    reason: str | None


class PreparedUnit(ClosedStrict, ResponseModel):
    """Planned-unit declarations, including the spellings retained in frozen matrices."""

    id: UUID
    label: str | None
    position: int
    sample_role: SampleRole
    design_role: DesignRoleInput
    block_label: str | None
    whole_plot_label: str | None = Field(default=None, exclude_if=lambda value: value is None)
    replicate_group: str | None
    replicate_kind: ReplicateKindInput | Literal["biological", "technical"]
    placement: str | None
    conditions: list[PreparedCondition] = Field(default_factory=list)

    @property
    def current_replicate_kind(self) -> ReplicateKindInput:
        """Return the current label without changing the retained payload's hash."""
        if self.replicate_kind == "biological":
            return "independent"
        if self.replicate_kind == "technical":
            return "grouped"
        return self.replicate_kind


JobStateName = Literal["queued", "running", "succeeded", "failed", "cancelled"]


class PreparedJob(ClosedStrict):
    """Latest operational attempt request, independently of retained science."""

    id: UUID
    spec_version_id: UUID
    state: JobStateName
    failure_code: ResponseFailureCode | None
    control_revision: Revision
    created_at: datetime


class PreparedAcquisition(ClosedStrict):
    """Frozen labels of the acquisition actually consumed by the scalar."""

    id: UUID
    source_kind: Literal["timeseries", "assay"]
    instrument_label: str | None
    channel_label: str | None
    technical_replicate_label: str | None


class PreparedEvidence(ClosedStrict):
    """Small consumed output and provenance facts; no retained files are inspected."""

    output: SpecOutput
    output_unit: RetainedUnit | None
    rate: RetainedRateContext | None = Field(default=None, exclude_if=lambda v: v is None)
    acquisition: PreparedAcquisition | None
    metric_id: UUID
    metric_name: str
    window: RetainedWindow
    selected_count: int = Field(ge=0, le=25_000_000)
    resolver_exclusions: dict[ResolverReason, Annotated[int, Field(ge=0)]]
    censoring_bounds: ScalarCensoringBounds | None = Field(
        default=None, exclude_if=lambda v: v is None
    )


RefreshStatus = Literal["current", "needed", "queued", "running", "failed", "cancelled"]


class PreparedRefresh(ClosedStrict):
    """Current dependency identity and matching operational state for one bounded refresh."""

    dependency_digest: Digest
    status: RefreshStatus
    job_id: UUID | None


_OPTIONAL_CELL_FIELDS = ("resolver_implementation_digest", "refresh", "value_change")


class PreparedCell(ClosedStrict, ResponseModel):
    """Retained outcome and independent numerical freshness and job state."""

    model_config = ConfigDict(
        json_schema_extra=allow_omitted_response_fields(*_OPTIONAL_CELL_FIELDS)
    )

    response_id: UUID
    spec_version_id: UUID | None = None
    analysis_run_id: UUID | None = None
    analysis_result_id: UUID | None = None
    input_manifest_id: UUID | None = None
    method: MethodName | None = None
    implementation_digest: Digest | None = None
    resolver_implementation_digest: Digest | None = None
    refresh: PreparedRefresh | None = None
    value_change: ResponseValueChange | None = None
    run_data_revision: Revision | None = None
    catalogue_epoch: Revision | None = None
    plan_registration_id: UUID | None = None
    plan_digest: Digest | None = None
    freshness: Freshness
    freshness_reasons: list[FreshnessReason] = Field(default_factory=list)
    unavailable_reason: UnavailableReason | None = None
    scalar: RetainedResponseResult | None = None
    rate_interval: RateInterval | None = Field(default=None, exclude_if=lambda v: v is None)
    evidence: PreparedEvidence | None = None
    non_default_choices: list[RegisteredChoiceKey] = Field(
        default_factory=list, exclude_if=lambda v: not v
    )
    latest_job: PreparedJob | None = None

    @model_serializer(mode="wrap")
    def preserve_retained_field_presence(
        self, handler: SerializerFunctionWrapHandler
    ) -> SerializedFields:
        """Keep frozen payload bytes stable when newer fields were absent at capture."""
        value = handler(self)
        for field in _OPTIONAL_CELL_FIELDS:
            if field not in self.model_fields_set:
                value.pop(field, None)
        return value


class PreparedRun(ClosedStrict):
    """One actual run with current home context or explicitly labeled reference state."""

    id: UUID
    name: str
    data_revision: Revision
    archived: bool
    membership: Literal["home", "reference"]
    reference_label: str | None
    reference_removed_at: datetime | None
    unit: PreparedUnit | None
    cells: list[PreparedCell]


class PreparedGroupCount(ClosedStrict):
    """Disjoint complete scoped cohort counts, including unblocked and unplanned runs."""

    membership: Literal["home", "reference"]
    archived: bool
    sample_role: SampleRole | None
    block_label: str | None
    count: int = Field(ge=0)


class PreparedTotals(ClosedStrict):
    """Complete scoped totals, distinct from the number of rows in a page."""

    home_runs: int = Field(ge=0)
    references: int = Field(ge=0)
    runs: int = Field(ge=0)
    active_responses: int = Field(ge=0)
    unexecuted_units: int = Field(ge=0)
    groups: list[PreparedGroupCount]


class PreparedFactorColumn(ClosedStrict):
    """Describe one consumed immutable factor version without current catalogue lookup."""

    factor_id: UUID
    factor_version_id: UUID
    factor_name: str
    kind: Literal["numeric", "categorical"]
    unit_id: UUID | None
    dimensionless: bool


class PreparedTreatmentGroup(ClosedStrict):
    """Identify a treatment and its visible ordered member slice across pages."""

    id: Digest
    run_ids: list[UUID]
    total_runs: int = Field(ge=1)
    first_member_index: int = Field(ge=0)
    visible_runs: int = Field(ge=1)
    continued_before: bool
    continued_after: bool


class FilterFactorReason(ClosedStrict):
    """Identify the selected factor version missing from a candidate run."""

    kind: Literal["factor"]
    factor_version_id: UUID


class FilterResponseReason(ClosedStrict):
    """Carry the prepared response evidence that prevented a numeric comparison."""

    kind: Literal["response"]
    freshness: Freshness
    freshness_reasons: list[FreshnessReason]
    unavailable_reason: UnavailableReason | None
    outcome_reason: BalanceResultReason
    failure_code: ResponseFailureCode | None


class FilterExclusion(ClosedStrict):
    """Identify a candidate run and explain why the filter could not assess it."""

    run_id: UUID
    run_name: str
    reason: Annotated[FilterFactorReason | FilterResponseReason, Field(discriminator="kind")]


class FilterCoverage(ClosedStrict):
    """Count comparisons and retain all exclusions from the original cohort."""

    evaluated_runs: int = Field(ge=0)
    not_evaluable_runs: int = Field(ge=0)
    exclusions: list[FilterExclusion]

    @model_validator(mode="after")
    def _check_exclusion_count(self) -> Self:
        if self.not_evaluable_runs != len(self.exclusions):
            raise ValueError("Not-evaluable run count must match the exclusions")
        return self


_OPTIONAL_PROJECTION_FIELDS = (
    "factor_columns",
    "filtered_runs",
    "treatment_groups",
    "filter_coverage",
)


class PreparedStudy(ClosedStrict, ResponseModel):
    """Detached coherent response cohort reusable by summary, completion and exports."""

    model_config = ConfigDict(
        json_schema_extra=allow_omitted_response_fields(*_OPTIONAL_PROJECTION_FIELDS)
    )

    schema_version: Literal[1] = 1
    experiment_id: UUID
    experiment_name: str
    record_revision: Revision
    context_revision: Revision
    catalogue_epoch: Revision
    active_plan_id: UUID | None
    active_plan_digest: Digest | None
    selection: PreparedSelection
    resolved_run_ids: list[UUID]
    cohort_complete: bool
    over_capacity: bool
    totals: PreparedTotals
    responses: list[PreparedResponse]
    specs: list[PreparedSpec]
    rows: list[PreparedRun]

    factor_columns: list[PreparedFactorColumn] = Field(default_factory=list)
    filtered_runs: int | None = Field(None, ge=0)
    treatment_groups: list[PreparedTreatmentGroup] = Field(default_factory=list)
    filter_coverage: FilterCoverage | None = None

    @model_serializer(mode="wrap")
    def preserve_matrix_projection_presence(
        self, handler: SerializerFunctionWrapHandler
    ) -> SerializedFields:
        """Keep immutable prepared payloads unchanged when new fields were absent."""
        value = handler(self)
        for field in _OPTIONAL_PROJECTION_FIELDS:
            if field not in self.model_fields_set:
                value.pop(field, None)
        return value
