"""Descriptive summaries of an explicitly resolved retained response cohort."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.experiment_design import ConditionKindInput, ReplicateKindInput
from app.schemas.experiments import Revision
from app.schemas.prepared_study import (
    PreparedResponse,
    PreparedSelection,
    PreparedSpec,
    PreparedTotals,
    SampleRole,
)
from app.schemas.retained_inputs import Digest, RetainedUnit

ExclusionReason = Literal[
    "reference",
    "archived",
    "unplanned",
    "blank",
    "unclassified",
    "stale",
    "uncomputed",
    "unavailable",
    "missing",
    "incompatible",
    "ambiguous",
]


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class SummaryOptions(_Closed):
    """Select an exact factor and its authored condition source together."""

    factor_id: UUID | None = None
    condition_kind: ConditionKindInput | None = None

    @model_validator(mode="after")
    def require_condition_source(self):
        """Prevent implicit planned-to-recorded fallback or inferred factor selection."""
        if (self.factor_id is None) != (self.condition_kind is None):
            raise ValueError("factor_id and condition_kind must be supplied together")
        return self


class RunStatistics(_Closed):
    """Finite descriptive values, with one retained scalar per eligible run."""

    run_count: int = Field(ge=0)
    minimum: float | None = Field(allow_inf_nan=False)
    median: float | None = Field(allow_inf_nan=False)
    maximum: float | None = Field(allow_inf_nan=False)
    mean: float | None = Field(allow_inf_nan=False)


class RoleStatistics(_Closed):
    """Descriptive statistics for one declared role inside one block."""

    sample_role: Literal["treatment", "control"]
    statistics: RunStatistics


class RangeCounts(_Closed):
    """Inclusive range accounting over eligible current values."""

    below: int = Field(ge=0)
    within: int = Field(ge=0)
    above: int = Field(ge=0)


class BlockSummary(_Closed):
    """A declared block or the separate unblocked cohort, without normalization."""

    block_label: str | None
    candidate_count: int = Field(ge=0)
    exclusions: dict[ExclusionReason, Annotated[int, Field(ge=0)]]
    statistics: RunStatistics
    roles: list[RoleStatistics]
    range_counts: RangeCounts | None


class FactorValueSummary(_Closed):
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


class FactorSummary(_Closed):
    """Exact condition groups and an explicit count of absent authored values."""

    factor_id: UUID
    condition_kind: ConditionKindInput
    missing_condition_count: int = Field(ge=0)
    groups: list[FactorValueSummary]


class SummaryMember(_Closed):
    """One eligible retained value, with optional dense objective rank."""

    run_id: UUID
    value: float = Field(allow_inf_nan=False)
    analysis_run_id: UUID
    analysis_result_id: UUID
    input_manifest_id: UUID
    rank: int | None = Field(ge=1)
    score: str | None


class ResponseSummary(_Closed):
    """Complete denominators and block summaries with a paged eligible run display."""

    response: PreparedResponse
    output_unit: RetainedUnit | None
    candidate_count: int = Field(ge=0)
    eligible_count: int = Field(ge=0)
    exclusions: dict[ExclusionReason, Annotated[int, Field(ge=0)]]
    blocks: list[BlockSummary]
    factor: FactorSummary | None
    members: list[SummaryMember]


class SummaryRunContext(_Closed):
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


class PreparedSummary(_Closed):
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
