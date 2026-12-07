"""Descriptive summaries of an explicitly resolved retained response cohort."""

from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

from app.schemas.common import (
    ClosedStrict,
    Digest,
    FiniteFloat,
    ResponseModel,
    Revision,
    SerializedFields,
    allow_omitted_response_fields,
)
from app.schemas.experiment_design import ConditionKindInput, ReplicateKindInput
from app.schemas.prepared_study import (
    PreparedResponse,
    PreparedSelection,
    PreparedSpec,
    PreparedTotals,
    SampleRole,
)
from app.schemas.retained_balance_results import BalanceBasis, BalanceUnit
from app.schemas.retained_inputs import RetainedUnit

CohortExclusion = Literal["reference", "archived", "unplanned", "blank", "unclassified"]
ExclusionReason = Literal[
    CohortExclusion,
    "stale",
    "uncomputed",
    "unavailable",
    "method_not_runnable",
    "missing",
    "incompatible",
    "ambiguous",
    "bounded",
]


class SummaryOptions(ClosedStrict, ResponseModel):
    """Select an exact factor and its authored condition source together."""

    model_config = ConfigDict(json_schema_extra=allow_omitted_response_fields("second_factor_id"))

    factor_id: UUID | None = None
    condition_kind: ConditionKindInput | None = None
    second_factor_id: UUID | None = None

    @model_validator(mode="after")
    def require_condition_source(self) -> Self:
        """Prevent implicit planned-to-recorded fallback or inferred factor selection."""
        if (self.factor_id is None) != (self.condition_kind is None):
            raise ValueError("factor_id and condition_kind must be supplied together")
        if self.second_factor_id is not None and (
            self.factor_id is None or self.second_factor_id == self.factor_id
        ):
            raise ValueError("second_factor_id requires a distinct primary factor")
        return self

    @model_serializer(mode="wrap")
    def preserve_retained_field_presence(
        self, handler: SerializerFunctionWrapHandler
    ) -> SerializedFields:
        """Keep historical summary options unchanged when no second factor was stored."""
        value = handler(self)
        if "second_factor_id" not in self.model_fields_set:
            value.pop("second_factor_id", None)
        return value


class RunStatistics(ClosedStrict):
    """Finite descriptive values, with one retained scalar per eligible run."""

    run_count: int = Field(ge=0)
    minimum: FiniteFloat | None
    median: FiniteFloat | None
    maximum: FiniteFloat | None
    mean: FiniteFloat | None


class RoleStatistics(ClosedStrict):
    """Descriptive statistics for one declared role in a cohort."""

    sample_role: Literal["treatment", "control"]
    statistics: RunStatistics


class RangeCounts(ClosedStrict):
    """Inclusive range accounting over eligible current values."""

    below: int = Field(ge=0)
    within: int = Field(ge=0)
    above: int = Field(ge=0)


class CohortSummary(ClosedStrict):
    """Denominators and descriptive statistics for a cohort of runs."""

    candidate_count: int = Field(ge=0)
    exclusions: dict[ExclusionReason, Annotated[int, Field(ge=0)]]
    statistics: RunStatistics
    roles: list[RoleStatistics]
    range_counts: RangeCounts | None


class BlockSummary(CohortSummary):
    """A declared block or the separate unblocked cohort, without normalization."""

    block_label: str | None


class FactorValueSummary(ClosedStrict):
    """One exact authored factor value and version within a declared block."""

    block_label: str | None
    factor_version_id: UUID
    factor_name: str
    value_numeric: str | None
    value_categorical: str | None
    unit_id: UUID | None
    dimensionless: bool
    statistics: RunStatistics
    roles: list[RoleStatistics]


class FactorSummary(ClosedStrict):
    """Exact condition groups and an explicit count of absent authored values."""

    factor_id: UUID
    condition_kind: ConditionKindInput
    missing_condition_count: int = Field(ge=0)
    groups: list[FactorValueSummary]


class SummaryMember(ClosedStrict):
    """One eligible retained value, with optional dense objective rank."""

    run_id: UUID
    value: FiniteFloat
    analysis_run_id: UUID
    analysis_result_id: UUID
    input_manifest_id: UUID
    rank: int | None = Field(ge=1)
    score: str | None
    tied: bool


class SummaryPlotCondition(ClosedStrict):
    """An exact consumed factor assignment for one plot axis or colour."""

    factor_version_id: UUID
    factor_name: str
    value_numeric: str | None
    value_categorical: str | None
    unit_id: UUID | None
    dimensionless: bool


class SummaryPlotPoint(ClosedStrict):
    """One eligible scalar with retained execution pins and selected conditions."""

    run_id: UUID
    value: FiniteFloat
    analysis_run_id: UUID
    analysis_result_id: UUID
    input_manifest_id: UUID
    primary: SummaryPlotCondition | None
    secondary: SummaryPlotCondition | None


class SummaryPlot(ClosedStrict):
    """The complete eligible point set, independent of member ranking and paging."""

    points: list[SummaryPlotPoint]


class ResponseSummary(ClosedStrict):
    """Whole-cohort and block summaries with a paged eligible run display."""

    response: PreparedResponse
    output_unit: RetainedUnit | None
    balance_unit: BalanceUnit | BalanceBasis | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    candidate_count: int = Field(ge=0)
    eligible_count: int = Field(ge=0)
    exclusions: dict[ExclusionReason, Annotated[int, Field(ge=0)]]
    overall: CohortSummary
    blocks: list[BlockSummary]
    factor: FactorSummary | None
    members: list[SummaryMember]
    plot: SummaryPlot | None = None

    @model_serializer(mode="wrap")
    def preserve_retained_field_presence(
        self, handler: SerializerFunctionWrapHandler
    ) -> SerializedFields:
        """Preserve historical summary payloads that did not contain a plot."""
        value = handler(self)
        if "plot" not in self.model_fields_set:
            value.pop("plot", None)
        return value


class SummaryRunContext(ClosedStrict):
    """Declared cohort identity and replicate context, without an independence claim."""

    id: UUID
    name: str
    data_revision: Revision
    membership: Literal["home", "reference"]
    archived: bool
    reference_label: str | None
    reference_removed: bool
    sample_role: SampleRole | None
    block_label: str | None
    replicate_group: str | None
    replicate_kind: ReplicateKindInput | None


class PreparedSummary(ClosedStrict, ResponseModel):
    """Descriptive response summaries from one complete coherent prepared study."""

    schema_version: Literal[1] = 1
    experiment_id: UUID
    experiment_name: str
    record_revision: Revision
    context_revision: Revision
    catalogue_epoch: Revision
    active_plan_id: UUID | None
    active_plan_digest: Digest | None
    selection: PreparedSelection
    options: SummaryOptions
    totals: PreparedTotals
    runs: list[SummaryRunContext]
    specs: list[PreparedSpec]
    responses: list[ResponseSummary]
