"""Pydantic schemas for run-centric API endpoints."""

from datetime import datetime
from typing import Annotated, Any, Literal, Optional
from uuid import UUID

from pydantic import (
    MISSING,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    Strict,
    StringConstraints,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticKnownError

from app.core.listing import OffsetPage
from app.core.measurement_category import MeasurementCategoryType
from app.core.metric_filter import normalize_metric_filter, validate_metric_code
from app.core.quality import MeasurementQuality
from app.core.record_producers import OriginKind
from app.core.run_event_limits import (
    EVENT_TS_RAW_MAX,
    EVENT_TYPE_MAX,
    TIME_SOURCE_MAX,
    TIMEZONE_MAX,
)
from app.core.run_status import RunPatchStatus, RunStatusValue
from app.core.timezone import validate_iana_timezone
from app.schemas.analysis_choice_records import DefaultOrigin
from app.schemas.audit import CHANGE_REASON_FIELDS, ChangeReasonPayload
from app.schemas.choice_coverage import NotAChoice, choice_bearing
from app.schemas.common import (
    CommandReceiptRead,
    Digest,
    FiniteFloat,
    InstantText,
    JsonInteger,
    ResponseModel,
    StrictNumber,
    allow_omitted_response_fields,
)
from app.schemas.data_revision import DataRevision, RunDataRevision, parse_data_revision_wire
from app.schemas.dataset_citation import DatasetCitation
from app.schemas.experiment_design import TreatmentRead
from app.schemas.organisms import OrganismCode
from app.schemas.run_comparison_treatments import (
    MAX_TREATMENT_RUNS,
    ComparisonTimeReason,
    TreatmentGrid,
    TreatmentSeries,
    TreatmentSummary,
    TreatmentTimeResult,
    treatment_cap_refusal,
)
from app.schemas.run_facts import EventKindOrigin, EventSource, EventTrigger, OperationModeOrigin
from app.schemas.run_series import (
    LiveSeriesRepresentation,
    RunComparisonAssaySeries,
    RunComparisonSeries,
    RunDataVariable,
)
from app.schemas.samples import CanonicalStatus, EndpointReading, SampleRead
from app.schemas.series import (
    EventAlignment,
    EventKindCode,
    EventOccurrence,
    ObservationOrigin,
    SeriesDescriptor,
)
from app.schemas.vessels import RunScaleDescriptors

RunComparisonAlignmentMode = Literal["relative", "absolute"]
RunComparisonCompatibilityMode = Literal["warn", "strict"]
RunComparisonMissingReason = Literal[
    "no_numeric_measurements",
    "missing_anchor",
    "missing_absolute_timestamps",
    "missing_relative_time",
    "ineligible_observations",
]
RunComparisonWarningCode = Literal[
    "unit_mismatch",
    "basis_mismatch",
    "method_mismatch",
    "missing_anchor",
    "missing_phase",
    "unsafe_conversion",
    "series_downsampled",
    "missing_absolute_timestamps",
    "metadata_incomplete",
    "missing_relative_time",
    "non_numeric_skipped",
    "no_curated_measurements",
]
MIN_SEED = -(2**63)
MAX_SEED = 2**63 - 1
DiscoveryText = Annotated[str, Field(min_length=1)]
# Allowlist: the value reaches SQL, and three entries are JSON expressions, not columns.
RunSortField = Literal[
    "name",
    "status",
    "start_time",
    "end_time",
    "duration_hours",
    "created_at",
    "program",
    "site",
    "scale_l",
]
RunSortOrder = Literal["asc", "desc"]


class RunSummary(ResponseModel):
    """Summary information for a run in list views."""

    id: str
    name: str
    status: RunStatusValue
    data_revision: DataRevision
    timezone: Optional[str] = None
    origin_ts_utc: Optional[datetime] = None
    origin_kind: Optional[OriginKind] = None
    run_start_ts_utc: Optional[datetime] = None
    run_end_ts_utc: Optional[datetime] = None
    created_at: datetime
    experiment_id: Optional[str] = None
    program: Optional[DiscoveryText] = None
    site: Optional[DiscoveryText] = None
    scale_l: Optional[FiniteFloat] = None
    organism: Optional[DiscoveryText] = None
    product: Optional[DiscoveryText] = None
    model_key: Optional[DiscoveryText] = None
    operation_mode: Optional[DiscoveryText] = None
    campaign: Optional[DiscoveryText] = None
    seed: Optional[int] = Field(default=None, ge=MIN_SEED, le=MAX_SEED)
    tags: Optional[list[DiscoveryText]] = None
    duration_hours: Optional[FiniteFloat] = Field(default=None, ge=0)


class RunListItem(RunSummary):
    """A run-list row, which also names the run's experiment."""

    experiment_name: Optional[str]


# Part of the run detail ETag: a body shape change with no run write behind it, such as a
# backfilled column, must not revalidate a cached body that lacks the change.
RUN_DETAIL_REPRESENTATION = "run-detail-v7"


class OrganismRef(BaseModel):
    """The catalogue organism a run names, as the catalogue names it now."""

    model_config = ConfigDict(from_attributes=True)

    code: str
    scientific_name: str
    ncbi_taxonomy_id: int


class RunDetail(ResponseModel):
    """Detailed run information including metadata."""

    id: str
    name: str
    dataset_citation: DatasetCitation | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    description: Optional[str] = None
    status: RunStatusValue
    has_curated_generation: bool
    has_gas_source: bool
    vessel_id: UUID | None
    scale_descriptors: RunScaleDescriptors
    catalog_fingerprint: str
    server_release: Optional[str] = None
    data_revision: DataRevision
    timezone: Optional[str] = None
    origin_ts_utc: Optional[datetime] = None
    origin_kind: Optional[OriginKind] = None
    run_start_ts_utc: Optional[datetime] = None
    run_end_ts_utc: Optional[datetime] = None
    duration_hours: Optional[FiniteFloat] = Field(default=None, ge=0)
    organism: Optional[OrganismRef] = None
    strain: Optional[str] = None
    operation_mode: str | None = None
    operation_mode_origin: OperationModeOrigin | None = None
    run_metadata: Optional[dict[str, Any]] = Field(default=None, alias="metadata")
    experiment_id: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(populate_by_name=True)


class RunCommandResultRead(BaseModel):
    """Reference to the committed run or run child and the run's resulting revision."""

    kind: Literal[
        "run",
        "run_event",
        "process_phase",
        "sample",
        "assay_result",
        "data_source",
        "run_solution",
        "run_solution_addition",
    ]
    id: UUID
    data_revision: DataRevision


class RunCommandReceiptRead(CommandReceiptRead[RunCommandResultRead]):
    """Receipt of a run command, identical on first execution and replay."""


class RunUpdate(ChangeReasonPayload):
    """Request body for the run PATCH route, gated at workspace scientist or above."""

    # extra="forbid": values are set straight onto the ORM row, and a body-supplied
    # owner must not reach the write.
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, Field(min_length=1, max_length=255)] | MISSING = MISSING
    description: Optional[str] = None
    status: RunPatchStatus | MISSING = MISSING
    origin_ts_utc: Optional[InstantText] = None
    organism_code: Optional[Annotated[OrganismCode, Strict()]] = None
    strain: Optional[Annotated[str, Strict(), StringConstraints(max_length=200)]] = None

    @field_validator("name")
    @classmethod
    def _normalize_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("name must be a non-blank string")
        return value.strip()

    @field_validator("origin_ts_utc")
    @classmethod
    def _reject_null_origin(cls, value: Optional[datetime]) -> datetime:
        if value is None:
            raise ValueError("origin_ts_utc must not be null")
        return value

    @field_validator("strain", mode="before")
    @classmethod
    def _blank_strain_is_none(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip() or None
        return value

    @model_validator(mode="after")
    def _require_one_field(self) -> "RunUpdate":
        if not (self.model_fields_set - CHANGE_REASON_FIELDS):
            raise ValueError("at least one run field must be provided")
        return self


class RunListResponse(OffsetPage):
    """Paginated list of runs."""

    paging_after = "runs"
    runs: list[RunListItem]


class RunFacetBucket(BaseModel):
    """One run-discovery facet value and its filtered run count."""

    value: str | float | int
    label: str | None = Field(default=None, exclude_if=lambda value: value is None)
    count: int = Field(ge=1)


class RunFacetField(BaseModel):
    """Facet buckets and a separate count for runs without a value."""

    buckets: list[RunFacetBucket]
    missing_count: int = Field(ge=0)


class RunFacets(BaseModel):
    """Fixed run-discovery facet dimensions."""

    program: RunFacetField
    site: RunFacetField
    scale_l: RunFacetField
    organism: RunFacetField
    product: RunFacetField
    model_key: RunFacetField
    operation_mode: RunFacetField
    campaign: RunFacetField
    seed_source: RunFacetField | None = None
    seed: RunFacetField
    tags: RunFacetField


class RunFacetsResponse(ResponseModel):
    """Workspace-local facets for the current run filters."""

    total: int = Field(ge=0)
    facets: RunFacets


class ExpectedRunRevision(BaseModel):
    """One ordered comparison input with its required scientific revision."""

    run_id: Annotated[UUID, NotAChoice("Identifies the run for the revision check.")]
    expected_data_revision: Annotated[DataRevision, NotAChoice("Checks run freshness.")]

    @field_validator("expected_data_revision", mode="before", json_schema_input_type=str)
    @classmethod
    def _parse_expected_revision(cls, value: object) -> int:
        if not isinstance(value, str):
            raise ValueError("expected_data_revision must be a canonical decimal string")
        return parse_data_revision_wire(value)


class RunComparisonTimeRequest(ResponseModel):
    """One metric and requested hour for a cohort summary column."""

    metric_code: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1),
        BeforeValidator(validate_metric_code),
    ]
    requested_hours: FiniteFloat = Field(ge=-1_000_000, le=1_000_000)


@choice_bearing()
class RunComparisonRequest(ResponseModel):
    """Request body for comparing persisted run time series."""

    model_config = ConfigDict(
        json_schema_extra=allow_omitted_response_fields(
            "at_times", "event_anchor_kind", "occurrence", "group_by", "include_members"
        )
    )

    series_representation: Annotated[
        LiveSeriesRepresentation, NotAChoice("Identifies the series wire format.")
    ]
    group_by: Annotated[
        Literal["run", "treatment"], NotAChoice("Selects the response grouping.")
    ] = Field(default="run", exclude_if=lambda value: value == "run")
    include_members: Annotated[
        bool, NotAChoice("Includes reduced member series in treatment comparisons.")
    ] = Field(default=False, exclude_if=lambda value: not value)
    run_ids: list[str] = Field(min_length=1, json_schema_extra={"maxItems": MAX_TREATMENT_RUNS})
    expected_revisions: Optional[list[ExpectedRunRevision]] = None
    expected_catalog_fingerprint: Annotated[
        Optional[Digest], NotAChoice("Checks catalog freshness.")
    ] = None
    metrics: Optional[list[str]] = None
    alignment: RunComparisonAlignmentMode = "relative"
    max_points_per_series: JsonInteger = Field(default=1000, ge=10, le=10000)
    quality: Optional[list[MeasurementQuality]] = None
    event_anchor_kind: EventKindCode | None | MISSING = MISSING
    occurrence: EventOccurrence | None = Field(default=None, exclude_if=lambda value: value is None)
    phase_filter: Optional[str] = None
    requested_unit: Optional[str] = None
    compatibility_mode: RunComparisonCompatibilityMode = "warn"
    at_times: list[RunComparisonTimeRequest] = Field(
        default_factory=list, max_length=32, exclude_if=lambda v: not v
    )

    @model_validator(mode="before")
    @classmethod
    def _refuse_label_anchor(cls, value: object) -> object:
        if isinstance(value, dict) and "event_anchor" in value:
            raise ValueError("Use event_anchor_kind with a catalog event kind code")
        return value

    @model_validator(mode="after")
    def _validate_expected_revisions(self) -> "RunComparisonRequest":
        if self.expected_revisions is not None and (
            [str(item.run_id) for item in self.expected_revisions] != self.run_ids
        ):
            raise ValueError("expected_revisions must match run_ids in order")
        if self.occurrence is not None and type(self.event_anchor_kind) is not str:
            raise ValueError("occurrence requires event_anchor_kind")
        if self.group_by == "run":
            self.include_members = False
        return self

    @field_validator("run_ids", mode="before")
    @classmethod
    def _validate_run_cap(cls, value: object, info: ValidationInfo) -> object:
        if isinstance(value, list):
            if info.data.get("group_by") == "treatment":
                if len(value) > MAX_TREATMENT_RUNS:
                    raise treatment_cap_refusal()
            elif len(value) > 12:
                raise PydanticKnownError(
                    "too_long",
                    {"field_type": "List", "max_length": 12, "actual_length": len(value)},
                )
        return value

    @field_validator("run_ids")
    @classmethod
    def _normalize_run_ids(cls, value: list[str]) -> list[str]:
        normalized = []
        for raw_run_id in value:
            run_id = raw_run_id.strip()
            if not run_id:
                continue
            try:
                normalized.append(str(UUID(run_id)))
            except ValueError as exc:
                raise ValueError(f"run_ids contains an invalid UUID: {raw_run_id!r}") from exc
        if not normalized:
            raise ValueError("run_ids must include at least one run id")
        if len(set(normalized)) != len(normalized):
            raise ValueError("run_ids must not contain duplicates")
        return normalized

    @field_validator("metrics")
    @classmethod
    def _normalize_metrics(cls, value: Optional[list[str]]) -> Optional[list[str]]:
        if value is None:
            return None
        return normalize_metric_filter(value)

    @field_validator("phase_filter", "requested_unit")
    @classmethod
    def _normalize_optional_text(
        cls,
        value: Optional[str],
        info: ValidationInfo,
    ) -> Optional[str]:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("comparison context fields cannot be empty strings")
        if info.field_name == "phase_filter":
            return normalized.lower()
        return normalized

    @field_validator("quality")
    @classmethod
    def _normalize_quality(
        cls,
        value: Optional[list[MeasurementQuality]],
    ) -> Optional[list[MeasurementQuality]]:
        if value is None:
            return None
        normalized = list(dict.fromkeys(value))
        if not normalized:
            raise ValueError("quality must include at least one value when provided")
        return normalized


class RunDataDuplicateTime(ResponseModel):
    """One metric's repeated relative time and the source rows that reported it."""

    metric: str
    time_hours: float
    row_indexes: list[int]
    acquisition_id: UUID | None = None
    columns: list[str] = Field(default_factory=list)


class RunDataUnresolvedUnit(ResponseModel):
    """One column whose unit the pipeline could not use, why, and its row count.

    ``reason`` defaults to ``unresolved`` for job summaries recorded before the
    incompatible state existed.
    """

    column_name: str
    unit_symbol: Optional[str] = None
    row_count: int = Field(gt=0)
    reason: Literal["unresolved", "incompatible"] = "unresolved"


class RunDataMixedUnits(BaseModel):
    """Stored unit populations kept in separate series for one metric."""

    metric: str
    units: list[str | None]


class RunDataWarning(ResponseModel):
    """Run-level quality warning about the curated rows behind the response."""

    code: Literal["duplicate_timestamp", "unit_unresolved", "unit_mismatch"]
    message: str
    count: int = Field(gt=0)
    detail: list[RunDataDuplicateTime | RunDataUnresolvedUnit | RunDataMixedUnits] = Field(
        default_factory=list
    )


class RunQualityExclusion(BaseModel):
    """Quality-excluded rows in one run, metric and stored-unit population."""

    descriptor: SeriesDescriptor
    run_id: str
    variable_name: str
    unit: str | None
    quality: MeasurementQuality
    count: int = Field(gt=0)


class RunEligibilityExclusion(BaseModel):
    """Rows withheld before quality/reduction for an unresolved identity or a censored value."""

    run_id: UUID
    acquisition_id: UUID | None
    measurement_type_id: UUID | None
    variable_name: str | None
    unit_id: UUID | None
    unit: str | None
    ineligibility_reason: Literal[
        "acquisition_unresolved",
        "metric_identity_unresolved",
        "observation_withheld",
        "evidence_unresolved",
        "unit_provenance_missing",
        "metric_lineage_mismatch",
        "unit_lineage_mismatch",
        "mapping_unconfirmed",
        "reported_unit_unresolved",
        "reported_unit_incompatible",
        "reported_unit_missing",
        "canonical_unit_missing",
        "source_unit_assumed",
        "unit_evidence_unreviewed",
        "gas_flow_unchecked",
        "result_censored",
    ]
    count: int = Field(gt=0)


class ScientificMetricDefinition(BaseModel):
    """Catalog classification owned by a scientific dataset's catalog digest."""

    code: str
    measurement_category: Optional[MeasurementCategoryType]


class RunAssayPlotGroup(ResponseModel):
    """Columns for independent assay results sharing one plot descriptor."""

    descriptor: SeriesDescriptor
    acquisition_id: UUID
    metric_code: str
    metric_display_name: str
    canonical_status: CanonicalStatus
    unit_symbol: str | None
    model_config = ConfigDict(
        json_schema_extra=allow_omitted_response_fields("display_only_reason")
    )
    display_only_reason: str | None = Field(default=None, exclude_if=lambda reason: reason is None)
    positions: list[int]
    ids: list[UUID]
    sample_ids: list[UUID]
    observation_origins: list[ObservationOrigin | None]
    reported_values: list[FiniteFloat | None]
    canonical_values: list[FiniteFloat | None]
    qualities: list[MeasurementQuality]
    censoring: list[Literal["left", "right"] | None]


class RunDataResponse(ResponseModel):
    """Run time-series response with global and per-variable time grids."""

    series_representation: LiveSeriesRepresentation
    run_id: str
    catalog_fingerprint: str
    metric_definitions: list[ScientificMetricDefinition]
    samples: list[SampleRead]
    assay_results: list[RunAssayPlotGroup]
    assay_censored_results: list[RunAssayPlotGroup] = Field(default_factory=list)
    sample_total: int
    assay_result_total: int
    assay_censored_total: int = Field(default=0, ge=0)
    assay_projection_count: int = Field(default=0, ge=0)
    assay_eligibility_exclusions: list[RunEligibilityExclusion] = Field(default_factory=list)
    assay_quality_exclusions: list[RunQualityExclusion] = Field(default_factory=list)
    events: list["KindedRunEventSummary"]
    phases: list["ProcessPhaseRead"]
    data_revision: DataRevision
    origin_ts_utc: Optional[datetime] = None
    origin_kind: Optional[OriginKind] = None
    unified_time: list[FiniteFloat]
    model_config = ConfigDict(
        json_schema_extra=allow_omitted_response_fields(
            "reported_variables",
            "reported_assays",
            "reported_assay_total",
            "endpoints",
            "endpoints_truncated",
        )
    )
    endpoints: list[EndpointReading] = Field(default_factory=list, exclude_if=lambda v: not v)
    endpoints_truncated: bool = Field(default=False, exclude_if=lambda v: not v)
    reported_variables: list[RunDataVariable] = Field(
        default_factory=list, exclude_if=lambda v: not v
    )
    reported_assays: list[RunAssayPlotGroup] = Field(
        default_factory=list, exclude_if=lambda v: not v
    )
    reported_assay_total: int = Field(default=0, ge=0, exclude_if=lambda n: n == 0)
    variables: list[RunDataVariable]
    quality_filter: list[MeasurementQuality]
    quality_exclusions: list[RunQualityExclusion] = Field(default_factory=list)
    eligibility_exclusions: list[RunEligibilityExclusion] = Field(default_factory=list)
    downsampled: bool = False
    downsample_method: Optional[Literal["minmax"]] = None
    warnings: list[RunDataWarning] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_variable_times(self) -> "RunDataResponse":
        if self.unified_time != sorted(set(self.unified_time)):
            raise ValueError("unified_time must be sorted and unique")

        if not self.quality_filter:
            raise ValueError("quality_filter must name at least one quality value")
        allowed = set(self.quality_filter)
        for variable in (*self.variables, *self.reported_variables):
            qualities = variable.qualities
            excluded = set(qualities if isinstance(qualities, list) else [qualities]) - allowed
            if excluded:
                raise ValueError(
                    f"{variable.variable_name} carries qualities outside quality_filter: "
                    + ", ".join(sorted(excluded))
                )

        if self.downsampled != any(
            variable.downsampled for variable in (*self.variables, *self.reported_variables)
        ):
            raise ValueError("downsampled must reflect the per-variable flags")
        if self.downsampled != (self.downsample_method is not None):
            raise ValueError("downsample_method is set when and only when downsampled is true")

        unified_times = set(self.unified_time)
        for variable in (*self.variables, *self.reported_variables):
            missing_times = set(variable.times) - unified_times
            if missing_times:
                missing = ", ".join(str(time_point) for time_point in sorted(missing_times))
                raise ValueError(
                    f"{variable.variable_name} times must exist in unified_time: {missing}"
                )
        return self


class RunComparisonAlignment(ResponseModel):
    """Describes how comparison series should be positioned on the x-axis."""

    mode: RunComparisonAlignmentMode
    x_field: Literal["times", "timestamps"]
    sparse: Literal[True] = True
    interpolation: Literal["none", "linear_bracketed"] = "none"

    @model_validator(mode="after")
    def _validate_x_field(self) -> "RunComparisonAlignment":
        expected_x_field = "timestamps" if self.mode == "absolute" else "times"
        if self.x_field != expected_x_field:
            raise ValueError(f"x_field must be {expected_x_field!r} when mode is {self.mode!r}")
        return self


class RunComparisonMetric(ResponseModel):
    """Metric available across at least one compared run."""

    measurement_category: Optional[MeasurementCategoryType] = None
    variable_name: str
    variable_display_name: str
    units: list[str]
    run_ids: list[str]


class RunComparisonMissingSeries(ResponseModel):
    """Requested or discovered run/metric pair the response does not plot, and why."""

    run_id: str
    variable_name: str
    descriptor: SeriesDescriptor | None = None
    reason: RunComparisonMissingReason


class RunComparisonWarning(ResponseModel):
    """Structured comparison compatibility warning."""

    code: RunComparisonWarningCode
    message: str
    detail: dict[str, Any] = Field(default_factory=dict)


class RunComparisonTimeResult(RunComparisonTimeRequest):
    """The nearest full-resolution observation and the outcome of the tolerance check."""

    run_id: str
    series_count: int
    acquisition_id: UUID | None = None
    unit: str | None = None
    value: FiniteFloat | None = None
    observation_hours: FiniteFloat | None = None
    distance_hours: FiniteFloat | None = None
    tie_count: int = 0
    reason: ComparisonTimeReason | None = None


class ComparisonRequestOrigin(ResponseModel):
    """A choice supplied by the caller of a live comparison."""

    kind: Literal["request"] = "request"


class RunComparisonResponse(ResponseModel):
    """Backend-backed comparison of sparse channel and assay observations."""

    model_config = ConfigDict(
        json_schema_extra=allow_omitted_response_fields(
            "at_time_results",
            "series",
            "assay_series",
            "anchor_origin",
            "occurrence_origin",
            "treatments",
            "treatment_grids",
            "treatment_series",
            "treatment_summaries",
            "t_quantiles",
        )
    )

    series_representation: LiveSeriesRepresentation
    request: RunComparisonRequest
    calculation_version: int
    fingerprint: str
    catalog_fingerprint: str
    input_revisions: list[RunDataRevision]
    events: dict[str, list["KindedRunEventSummary"]] = Field(default_factory=dict)
    event_alignment: EventAlignment | None = None
    anchor_origin: ComparisonRequestOrigin | DefaultOrigin | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    occurrence_origin: ComparisonRequestOrigin | DefaultOrigin | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    alignment: RunComparisonAlignment
    runs: list[RunSummary]
    metrics: list[RunComparisonMetric]
    series: list[RunComparisonSeries] | MISSING = MISSING
    assay_series: list[RunComparisonAssaySeries] = Field(
        default_factory=list, exclude_if=lambda v: not v
    )
    missing_series: list[RunComparisonMissingSeries]
    warnings: list[RunComparisonWarning]
    quality_filter: list[MeasurementQuality]
    quality_exclusions: list[RunQualityExclusion] = Field(default_factory=list)
    eligibility_exclusions: list[RunEligibilityExclusion] = Field(default_factory=list)
    at_time_results: list[RunComparisonTimeResult | TreatmentTimeResult] = Field(
        default_factory=list, exclude_if=lambda v: not v
    )

    treatments: list[TreatmentRead] | MISSING = MISSING
    treatment_grids: list[TreatmentGrid] | MISSING = MISSING
    treatment_series: list[TreatmentSeries] | MISSING = MISSING
    treatment_summaries: list[TreatmentSummary] | MISSING = MISSING
    t_quantiles: dict[int, FiniteFloat] | MISSING = MISSING

    @model_validator(mode="after")
    def _validate_quality_filter(self) -> "RunComparisonResponse":
        if not self.quality_filter:
            raise ValueError("quality_filter must name at least one quality value")
        allowed = set(self.quality_filter)
        series = self.series if isinstance(self.series, list) else []
        for entry in (*series, *self.assay_series):
            excluded = set(entry.qualities) - allowed
            if excluded:
                raise ValueError(
                    f"{entry.variable_name} carries qualities outside quality_filter: "
                    + ", ".join(sorted(excluded))
                )
        return self


class RunEventSummary(ResponseModel):
    """Summary of a run event."""

    id: str
    event_type: str
    event_ts_utc: Optional[datetime] = None
    time_source: str
    description: Optional[str] = None
    created_at: datetime
    created_by: Optional[str] = None


class KindedRunEventSummary(RunEventSummary):
    """A run event with its catalog kind, which charts rank and Compare aligns on."""

    event_kind: str
    source: EventSource | None = Field(default=None, exclude_if=lambda value: value is None)


class ClassifiedRunEventRead(KindedRunEventSummary):
    """An event on the run detail page with its kind, origin, and optional trigger."""

    kind_origin: EventKindOrigin
    trigger: EventTrigger | None = None


@choice_bearing()
class RunEventCreate(BaseModel):
    """Schema for creating a new run event."""

    event_type: str = Field(..., max_length=EVENT_TYPE_MAX)
    event_ts_utc: Annotated[Optional[InstantText], NotAChoice("Records the event timestamp.")] = (
        None
    )
    event_ts_raw: Annotated[Optional[str], NotAChoice("Preserves the source timestamp.")] = Field(
        None, max_length=EVENT_TS_RAW_MAX
    )
    time_source: Annotated[str, NotAChoice("Identifies the source of the timestamp.")] = Field(
        "manual", max_length=TIME_SOURCE_MAX
    )
    timezone: Annotated[
        Optional[str], NotAChoice("Records the time zone of the source timestamp.")
    ] = Field(None, max_length=TIMEZONE_MAX)
    description: Annotated[Optional[str], NotAChoice("Describes the event.")] = None
    metadata: Annotated[
        Optional[dict[str, Any]], NotAChoice("Preserves supplemental event metadata.")
    ] = None

    @field_validator("timezone")
    @classmethod
    def _validate_timezone(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return value
        validate_iana_timezone(value)
        return value


class RunEventsResponse(BaseModel):
    """List of events for a run."""

    run_id: str
    events: list[ClassifiedRunEventRead]
    total: int


class ProcessPhaseRead(ResponseModel):
    """Run process phase interval."""

    id: UUID
    run_id: UUID
    phase_type: str
    start_event_id: Optional[UUID] = None
    end_event_id: Optional[UUID] = None
    start_ts_utc: Optional[datetime] = None
    end_ts_utc: Optional[datetime] = None
    start_time_hours: Optional[float] = None
    end_time_hours: Optional[float] = None
    description: Optional[str] = None
    phase_metadata: Optional[dict[str, Any]] = Field(default=None, alias="metadata")
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(populate_by_name=True)


class ProcessPhaseCreate(BaseModel):
    """Schema for creating a process phase interval."""

    phase_type: str = Field(..., min_length=1, max_length=50)
    start_event_id: Optional[UUID] = None
    end_event_id: Optional[UUID] = None
    start_ts_utc: Optional[InstantText] = None
    end_ts_utc: Optional[InstantText] = None
    start_time_hours: Optional[StrictNumber] = None
    end_time_hours: Optional[StrictNumber] = None
    description: Optional[str] = None
    metadata: Optional[dict[str, Any]] = None

    @field_validator("phase_type")
    @classmethod
    def _normalize_phase_type(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not normalized:
            raise ValueError("phase_type must not be empty")
        return normalized


class ProcessPhaseUpdate(ChangeReasonPayload):
    """Schema for updating a process phase interval."""

    phase_type: str | MISSING = Field(default=MISSING, min_length=1, max_length=50)
    start_event_id: Optional[UUID] = None
    end_event_id: Optional[UUID] = None
    start_ts_utc: Optional[InstantText] = None
    end_ts_utc: Optional[InstantText] = None
    start_time_hours: Optional[StrictNumber] = None
    end_time_hours: Optional[StrictNumber] = None
    description: Optional[str] = None
    metadata: Optional[dict[str, Any]] = None

    @field_validator("phase_type")
    @classmethod
    def _normalize_phase_type(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not normalized:
            raise ValueError("phase_type must not be empty")
        return normalized

    @model_validator(mode="after")
    def _validate_fields_present(self) -> "ProcessPhaseUpdate":
        if not (self.model_fields_set - CHANGE_REASON_FIELDS):
            raise ValueError("at least one process phase field must be provided")
        return self


class ProcessPhaseListResponse(BaseModel):
    """List of process phases for a run."""

    run_id: str
    phases: list[ProcessPhaseRead]
    total: int


RunDataResponse.model_rebuild()

RunComparisonResponse.model_rebuild()
