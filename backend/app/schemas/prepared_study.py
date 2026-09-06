"""Closed detached study context and retained response projections."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.experiment_design import ConditionKindInput, DesignRoleInput, ReplicateKindInput
from app.schemas.experiment_responses import ResponseObjectiveInput
from app.schemas.experiments import Revision
from app.schemas.retained_inputs import (
    Digest,
    ResolverReason,
    RetainedScalarResult,
    RetainedUnit,
    RetainedWindow,
)
from app.schemas.scientific_specs import MethodName, ScientificSpecV1, SpecOutput

SampleRole = Literal["treatment", "control", "blank", "unclassified"]
FreshnessReason = Literal[
    "spec_changed", "method_changed", "run_changed", "catalogue_changed", "plan_changed"
]


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class PreparedSelection(_Closed):
    """Resolve a complete cohort before paging, with explicit reference opt-in."""

    run_ids: list[UUID] | None = Field(None, min_length=1, max_length=512)
    reference_run_ids: list[UUID] = Field(default_factory=list, max_length=12)
    response_ids: list[UUID] | None = Field(None, min_length=1, max_length=12)
    limit: int = Field(50, ge=1, le=200)
    offset: int = Field(0, ge=0)
    sort_response_id: UUID | None = None
    direction: Literal["asc", "desc"] = "asc"

    @model_validator(mode="after")
    def unique_selections(self):
        """Reject duplicate selection identities before resolving visibility."""
        for values in (self.run_ids, self.reference_run_ids, self.response_ids):
            if values is not None and len(values) != len(set(values)):
                raise ValueError("Selection identities must be unique")
        return self


class PreparedSpec(_Closed):
    """One immutable numerical definition, shared by columns and retained cells."""

    id: UUID
    response_id: UUID
    version: int
    spec_digest: Digest
    spec: ScientificSpecV1


class PreparedResponse(_Closed):
    """Current response presentation and the exact active numerical version."""

    id: UUID
    label: str
    position: int
    objective: ResponseObjectiveInput
    target_value: str | None
    range_low: str | None
    range_high: str | None
    is_primary: bool
    spec_version_id: UUID


class PreparedCondition(_Closed):
    """A planned or recorded assignment with its consumed immutable factor label."""

    id: UUID
    factor_id: UUID
    factor_version_id: UUID
    factor_name: str
    kind: ConditionKindInput
    value_numeric: str | None
    value_categorical: str | None
    unit_id: UUID | None
    dimensionless: bool
    provenance: str | None
    reason: str | None


class PreparedUnit(_Closed):
    """Current planned-unit declarations; absent units remain unplanned runs."""

    id: UUID
    label: str | None
    position: int
    sample_role: SampleRole
    design_role: DesignRoleInput
    block_label: str | None
    replicate_group: str | None
    replicate_kind: ReplicateKindInput
    placement: str | None
    conditions: list[PreparedCondition] = Field(default_factory=list)


class PreparedJob(_Closed):
    """Latest operational attempt request, independently of retained science."""

    id: UUID
    spec_version_id: UUID
    state: Literal["queued", "running", "succeeded", "failed", "cancelled"]
    failure_code: str | None
    control_revision: Revision
    created_at: datetime


class PreparedAcquisition(_Closed):
    """Frozen labels of the acquisition actually consumed by the scalar."""

    id: UUID
    source_kind: Literal["timeseries", "assay"]
    instrument_label: str | None
    channel_label: str | None
    technical_replicate_label: str | None


class PreparedEvidence(_Closed):
    """Small consumed output and provenance facts; no retained files are inspected."""

    output: SpecOutput
    output_unit: RetainedUnit | None
    acquisition: PreparedAcquisition | None
    metric_id: UUID
    metric_name: str
    window: RetainedWindow
    selected_count: int = Field(ge=0, le=25_000_000)
    resolver_exclusions: dict[ResolverReason, Annotated[int, Field(ge=0)]]


class PreparedCell(_Closed):
    """Retained outcome and independent numerical freshness and job state."""

    response_id: UUID
    spec_version_id: UUID | None = None
    analysis_run_id: UUID | None = None
    analysis_result_id: UUID | None = None
    input_manifest_id: UUID | None = None
    method: MethodName | None = None
    implementation_digest: Digest | None = None
    run_data_revision: Revision | None = None
    catalogue_epoch: Revision | None = None
    plan_registration_id: UUID | None = None
    plan_digest: Digest | None = None
    freshness: Literal["current", "stale", "uncomputed", "unavailable"]
    freshness_reasons: list[FreshnessReason] = Field(default_factory=list)
    unavailable_reason: Literal["retained_payload_unavailable"] | None = None
    scalar: RetainedScalarResult | None = None
    evidence: PreparedEvidence | None = None
    latest_job: PreparedJob | None = None


class PreparedRun(_Closed):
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


class PreparedGroupCount(_Closed):
    """Disjoint complete scoped cohort counts, including unblocked and unplanned runs."""

    membership: Literal["home", "reference"]
    archived: bool
    sample_role: SampleRole | None
    block_label: str | None
    count: int = Field(ge=0)


class PreparedTotals(_Closed):
    """Complete scoped totals, distinct from the number of rows in a page."""

    home_runs: int = Field(ge=0)
    references: int = Field(ge=0)
    runs: int = Field(ge=0)
    active_responses: int = Field(ge=0)
    unexecuted_units: int = Field(ge=0)
    groups: list[PreparedGroupCount]


class PreparedStudy(_Closed):
    """Detached coherent response cohort reusable by summary, completion and exports."""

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
