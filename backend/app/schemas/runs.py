"""Pydantic schemas for run-centric API endpoints."""

from datetime import datetime, timezone
from typing import Annotated, Any, Literal, Optional
from uuid import UUID

from pydantic import (
    BaseModel,
    Field,
    ValidationInfo,
    computed_field,
    field_validator,
    model_validator,
)

from app.core.auth import workspace_enforcement_enabled
from app.core.timezone import validate_iana_timezone
from app.schemas.common import Digest
from app.schemas.metrics import MeasurementCategoryType
from app.schemas.samples import AssayResultRead, SampleRead
from app.services.run_data_revisions import DataRevision, RunDataRevision, parse_data_revision_wire
from app.schemas.series import ObservationOrigin, SeriesDescriptor, SeriesRepresentation

RunComparisonAlignmentMode = Literal["relative", "absolute"]
RunComparisonCompatibilityMode = Literal["warn", "strict"]
RunComparisonMissingReason = Literal[
    "no_numeric_measurements",
    "missing_anchor",
    "missing_absolute_timestamps",
    "ineligible_observations",
]
RunComparisonSeriesFrame = Literal["anchor_relative", "run_relative", "absolute"]
MeasurementQuality = Literal["good", "suspect", "bad"]
RunOriginKind = Literal["declared", "derived"]
RunComparisonWarningCode = Literal[
    "unit_mismatch",
    "basis_mismatch",
    "method_mismatch",
    "missing_anchor",
    "missing_phase",
    "unsafe_conversion",
    "legacy_metric_identity",
    "series_downsampled",
    "missing_absolute_timestamps",
    "metadata_incomplete",
    "missing_relative_time",
    "non_numeric_skipped",
    "no_curated_measurements",
]
# Archived is a soft delete: the run list and every run count must skip it (#473, #475).
ARCHIVED_RUN_STATUS = "archived"
# `runs.status` has no CHECK constraint; keep in sync with `Run.status` in
# app/models/domain.py. No PATCH may set `archived`; only the admin DELETE does.
RunPatchStatus = Literal["draft", "running", "completed"]
MIN_SEED = -(2**63)
MAX_SEED = 2**63 - 1
DiscoveryText = Annotated[str, Field(min_length=1)]
# Starlette serializes with `allow_nan=False`, so an infinity reaching the encoder
# is a 500 with no route context; reject it in the response model instead (#649).
FiniteFloat = Annotated[float, Field(allow_inf_nan=False)]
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


class RunSummary(BaseModel):
    """Summary information for a run in list views."""

    id: str
    name: str
    status: str
    data_revision: DataRevision
    timezone: Optional[str] = None
    origin_ts_utc: Optional[datetime] = None
    origin_kind: Optional[RunOriginKind] = None
    run_start_ts_utc: Optional[datetime] = None
    run_end_ts_utc: Optional[datetime] = None
    created_at: datetime
    experiment_id: Optional[str] = None
    program: Optional[DiscoveryText] = None
    site: Optional[DiscoveryText] = None
    scale_l: Optional[float] = Field(default=None, allow_inf_nan=False)
    organism: Optional[DiscoveryText] = None
    product: Optional[DiscoveryText] = None
    model_key: Optional[DiscoveryText] = None
    operation_mode: Optional[DiscoveryText] = None
    anomaly_profile: Optional[DiscoveryText] = None
    campaign: Optional[DiscoveryText] = None
    seed: Optional[int] = Field(default=None, ge=MIN_SEED, le=MAX_SEED)
    tags: Optional[list[DiscoveryText]] = None
    duration_hours: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)


class RunDetail(BaseModel):
    """Detailed run information including metadata."""

    id: str
    name: str
    description: Optional[str] = None
    status: str
    catalog_fingerprint: str
    data_revision: DataRevision
    timezone: Optional[str] = None
    origin_ts_utc: Optional[datetime] = None
    origin_kind: Optional[RunOriginKind] = None
    run_start_ts_utc: Optional[datetime] = None
    run_end_ts_utc: Optional[datetime] = None
    run_metadata: Optional[dict[str, Any]] = Field(default=None, alias="metadata")
    experiment_id: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    model_config = {"populate_by_name": True}


class RunUpdate(BaseModel):
    """Request body for the run PATCH route, gated at workspace scientist or above."""

    # extra="forbid": values are set straight onto the ORM row, and a body-supplied
    # owner must not reach the write.
    model_config = {"extra": "forbid"}

    name: Optional[Annotated[str, Field(min_length=1, max_length=255)]] = None
    description: Optional[str] = None
    status: Optional[RunPatchStatus] = None
    origin_ts_utc: Optional[datetime] = None

    @field_validator("name")
    @classmethod
    def _normalize_name(cls, value: Optional[str]) -> str:
        if value is None or not value.strip():
            raise ValueError("name must be a non-blank string")
        return value.strip()

    @field_validator("status")
    @classmethod
    def _reject_null_status(cls, value: Optional[str]) -> str:
        if value is None:
            raise ValueError("status must not be null")
        return value

    @field_validator("origin_ts_utc")
    @classmethod
    def _validate_declared_origin(cls, value: Optional[datetime]) -> datetime:
        if value is None:
            raise ValueError("origin_ts_utc must not be null")
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("origin_ts_utc must include a UTC offset")
        return value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def _require_one_field(self) -> "RunUpdate":
        if not self.model_fields_set:
            raise ValueError("at least one run field must be provided")
        return self


class RunListResponse(BaseModel):
    """Paginated list of runs."""

    runs: list[RunSummary]
    total: int
    limit: int
    offset: int


RunSummaryAggregation = Literal["last", "mean", "min", "max"]
RunSummaryUnavailableReason = Literal[
    "multiple_series", "no_eligible_series", "no_numeric_measurements"
]

# Equal to the run list's page size, so a page needs exactly one request.
MAX_SUMMARY_RUNS = 50
MAX_SUMMARY_COLUMNS = 6
SPARKLINE_MAX_POINTS = 40


class RunSummaryQuality(BaseModel):
    """Curated measurement counts for one run, by quality flag."""

    good: int = Field(ge=0)
    suspect: int = Field(ge=0)
    bad: int = Field(ge=0)

    @property
    def total(self) -> int:
        """Every curated measurement the run holds."""
        return self.good + self.suspect + self.bad


class RunSummarySparkline(BaseModel):
    """One run's headline-metric trend, decimated for a 40x16 mark."""

    times: list[FiniteFloat]
    values: list[FiniteFloat]
    original_point_count: int = Field(ge=0)


class RunSummaryMetricValue(BaseModel):
    """One requested aggregation of one metric, for one run."""

    code: str
    aggregation: RunSummaryAggregation
    series_count: int = Field(default=0, ge=0)
    unavailable_reason: RunSummaryUnavailableReason | None = None
    excluded_observation_count: int = Field(default=0, ge=0)
    value: Optional[float] = Field(default=None, allow_inf_nan=False)
    unit: Optional[str] = None


class RunSummaryEntry(BaseModel):
    """Everything the runs list shows about a run beyond its own row."""

    run_id: str
    quality: RunSummaryQuality
    mappings_to_review: int = Field(ge=0)
    sparkline: Optional[RunSummarySparkline] = None
    sparkline_series_count: int = Field(default=0, ge=0)
    sparkline_unavailable_reason: RunSummaryUnavailableReason | None = None
    metrics: list[RunSummaryMetricValue] = Field(default_factory=list)


class RunSummaryColumn(BaseModel):
    """A requested metric column, resolved against the metrics reference."""

    code: str
    name: str
    aggregation: RunSummaryAggregation
    unit: Optional[str] = None


class RunSummaryMetric(BaseModel):
    """The metric the sparkline column draws, resolved once for the whole page."""

    code: str
    name: str
    unit: Optional[str] = None


class RunSummaryResponse(BaseModel):
    """Per-run quality, trend and metric aggregations for one page of the run list."""

    sparkline_metric: Optional[RunSummaryMetric] = None
    columns: list[RunSummaryColumn] = Field(default_factory=list)
    # Hidden runs are omitted, not reported: hidden and missing must be indistinguishable.
    runs: list[RunSummaryEntry] = Field(default_factory=list)


class RunFacetBucket(BaseModel):
    """One run-discovery facet value and its filtered run count."""

    value: str | float | int
    count: int = Field(ge=1)


class RunFacetField(BaseModel):
    """Bounded facet buckets plus a separate count for absent values."""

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
    anomaly_profile: RunFacetField
    campaign: RunFacetField
    seed: RunFacetField
    tags: RunFacetField


class RunFacetsResponse(BaseModel):
    """Workspace-local facets for the current run filters."""

    total: int = Field(ge=0)
    facets: RunFacets


class ExpectedRunRevision(BaseModel):
    """One ordered comparison input with its required scientific revision."""

    run_id: UUID
    expected_data_revision: DataRevision

    @field_validator("expected_data_revision", mode="before", json_schema_input_type=str)
    @classmethod
    def _parse_expected_revision(cls, value: object) -> int:
        if not isinstance(value, str):
            raise ValueError("expected_data_revision must be a canonical decimal string")
        return parse_data_revision_wire(value)


class RunComparisonRequest(BaseModel):
    """Request body for comparing persisted run time series."""

    series_representation: SeriesRepresentation
    run_ids: list[str] = Field(..., min_length=1, max_length=12)
    expected_revisions: Optional[list[ExpectedRunRevision]] = None
    expected_catalog_fingerprint: Optional[Digest] = None
    metrics: Optional[list[str]] = None
    alignment: RunComparisonAlignmentMode = "relative"
    max_points_per_series: int = Field(default=1000, ge=10, le=10000)
    quality: Optional[list[MeasurementQuality]] = None
    event_anchor: Optional[str] = None
    phase_filter: Optional[str] = None
    requested_unit: Optional[str] = None
    compatibility_mode: RunComparisonCompatibilityMode = "warn"

    @model_validator(mode="after")
    def _validate_expected_revisions(self) -> "RunComparisonRequest":
        if self.expected_revisions is not None and (
            [str(item.run_id) for item in self.expected_revisions] != self.run_ids
        ):
            raise ValueError("expected_revisions must match run_ids in order")
        return self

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
        if workspace_enforcement_enabled() and len(set(normalized)) != len(normalized):
            raise ValueError("run_ids must not contain duplicates")
        return list(dict.fromkeys(normalized))

    @field_validator("metrics")
    @classmethod
    def _normalize_metrics(cls, value: Optional[list[str]]) -> Optional[list[str]]:
        if value is None:
            return None
        normalized = [metric.strip() for metric in value if metric.strip()]
        if not normalized:
            raise ValueError("metrics must include at least one metric when provided")
        return list(dict.fromkeys(normalized))

    @field_validator("event_anchor", "phase_filter", "requested_unit")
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


class RunDataVariable(BaseModel):
    """Sparse time series data for a single variable within a run."""

    descriptor: SeriesDescriptor
    variable_name: str
    variable_display_name: str
    unit: Optional[str] = None
    observation_origins: list[ObservationOrigin]
    times: list[FiniteFloat]
    values: list[Optional[FiniteFloat]]
    qualities: list[MeasurementQuality]
    median_interval_hours: Optional[FiniteFloat]
    gap_after: list[bool]
    original_point_count: int
    downsampled: bool = False

    @computed_field
    @property
    def series_id(self) -> str:
        """Identify the acquisition and complete scientific view of this sequence."""
        return self.descriptor.series_id()

    @computed_field
    @property
    def acquisition_id(self) -> UUID:
        """Expose the acquisition independently of its opaque series key."""
        return self.descriptor.acquisition.id

    @model_validator(mode="after")
    def _validate_series_lengths(self) -> "RunDataVariable":
        if len(self.times) != len(self.observation_origins):
            raise ValueError("times and observation_origins must have the same length")
        if len(self.times) != len(self.values):
            raise ValueError("times and values must have the same length")
        if len(self.times) != len(self.qualities):
            raise ValueError("times and qualities must have the same length")
        if len(self.times) != len(self.gap_after):
            raise ValueError("times and gap_after must have the same length")
        if self.times != sorted(self.times):
            raise ValueError("times must be sorted in ascending order")
        if self.original_point_count < len(self.times):
            raise ValueError("original_point_count cannot be smaller than the returned points")
        if self.downsampled != (self.original_point_count > len(self.times)):
            raise ValueError("downsampled must reflect original_point_count against times")
        return self


class RunDataDuplicateTime(BaseModel):
    """One metric's repeated relative time and the source rows that reported it."""

    metric: str
    time_hours: float
    row_indexes: list[int]
    acquisition_id: UUID | None = None
    columns: list[str] = Field(default_factory=list)


class RunDataUnresolvedUnit(BaseModel):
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


class RunDataWarning(BaseModel):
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
    """Rows withheld before quality/reduction because their scientific identity is unresolved."""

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
        "reported_unit_unresolved",
        "reported_unit_incompatible",
        "reported_unit_missing",
        "canonical_unit_missing",
        "source_unit_assumed",
        "unit_evidence_unreviewed",
    ]
    count: int = Field(gt=0)


class ScientificMetricDefinition(BaseModel):
    """Catalog classification owned by a scientific dataset's catalog digest."""

    code: str
    measurement_category: Optional[MeasurementCategoryType]


class RunDataResponse(BaseModel):
    """Run time-series response with global and per-variable time grids."""

    series_representation: SeriesRepresentation
    run_id: str
    catalog_fingerprint: str
    metric_definitions: list[ScientificMetricDefinition]
    samples: list[SampleRead]
    assay_results: list[AssayResultRead]
    sample_total: int
    assay_result_total: int
    assay_projection_count: int = Field(default=0, ge=0)
    assay_eligibility_exclusions: list[RunEligibilityExclusion] = Field(default_factory=list)
    assay_quality_exclusions: list[RunQualityExclusion] = Field(default_factory=list)
    events: list["RunEventSummary"]
    phases: list["ProcessPhaseRead"]
    data_revision: DataRevision
    origin_ts_utc: Optional[datetime] = None
    origin_kind: Optional[RunOriginKind] = None
    unified_time: list[FiniteFloat]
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
        for variable in self.variables:
            excluded = set(variable.qualities) - set(self.quality_filter)
            if excluded:
                raise ValueError(
                    f"{variable.variable_name} carries qualities outside quality_filter: "
                    + ", ".join(sorted(excluded))
                )

        if self.downsampled != any(variable.downsampled for variable in self.variables):
            raise ValueError("downsampled must reflect the per-variable flags")
        if self.downsampled != (self.downsample_method is not None):
            raise ValueError("downsample_method is set when and only when downsampled is true")

        unified_times = set(self.unified_time)
        for variable in self.variables:
            missing_times = set(variable.times) - unified_times
            if missing_times:
                missing = ", ".join(str(time_point) for time_point in sorted(missing_times))
                raise ValueError(
                    f"{variable.variable_name} times must exist in unified_time: {missing}"
                )
        return self


class RunComparisonAlignment(BaseModel):
    """Describes how comparison series should be positioned on the x-axis."""

    mode: RunComparisonAlignmentMode
    x_field: Literal["time_hours", "ts_utc"]
    sparse: Literal[True] = True
    interpolation: Literal["none"] = "none"

    @model_validator(mode="after")
    def _validate_x_field(self) -> "RunComparisonAlignment":
        expected_x_field = "ts_utc" if self.mode == "absolute" else "time_hours"
        if self.x_field != expected_x_field:
            raise ValueError(f"x_field must be {expected_x_field!r} when mode is {self.mode!r}")
        return self


class RunComparisonPoint(BaseModel):
    """One persisted measurement point included in a comparison series."""

    observation_origin: ObservationOrigin
    time_hours: float
    ts_utc: Optional[datetime] = None
    value: float
    quality: MeasurementQuality


class RunComparisonSeries(BaseModel):
    """Sparse measurements for one run and one metric, in a single coordinate frame."""

    descriptor: SeriesDescriptor
    run_id: str
    variable_name: str
    variable_display_name: str
    unit: Optional[str] = None
    points: list[RunComparisonPoint]
    median_interval_hours: Optional[FiniteFloat]
    gap_after: list[bool]
    point_count: int
    original_point_count: int
    downsampled: bool = False
    frame: RunComparisonSeriesFrame
    anchor_event_type: Optional[str] = None

    @computed_field
    @property
    def series_id(self) -> str:
        """Identify the acquisition and complete scientific view of this sequence."""
        return self.descriptor.series_id()

    @computed_field
    @property
    def acquisition_id(self) -> UUID:
        """Expose the acquisition independently of its opaque series key."""
        return self.descriptor.acquisition.id

    @model_validator(mode="after")
    def _validate_frame(self) -> "RunComparisonSeries":
        if (
            self.descriptor.view.frame != self.frame
            or self.descriptor.view.anchor_event_type != self.anchor_event_type
        ):
            raise ValueError("Series frame fields must agree with its view descriptor")
        if (self.frame == "anchor_relative") != (self.anchor_event_type is not None):
            raise ValueError("anchor_event_type is set when and only when frame is anchor_relative")
        return self

    @model_validator(mode="after")
    def _validate_points(self) -> "RunComparisonSeries":
        if self.point_count != len(self.points):
            raise ValueError("point_count must match points length")
        if self.point_count != len(self.gap_after):
            raise ValueError("point_count must match gap_after length")
        if self.original_point_count < self.point_count:
            raise ValueError("original_point_count cannot be smaller than point_count")
        if self.downsampled != (self.original_point_count > self.point_count):
            raise ValueError("downsampled must reflect original_point_count against point_count")

        times = [point.time_hours for point in self.points]
        if times != sorted(times):
            raise ValueError("points must be sorted by time_hours")
        return self


class RunComparisonMetric(BaseModel):
    """Metric available across at least one compared run."""

    measurement_category: Optional[MeasurementCategoryType] = None
    variable_name: str
    variable_display_name: str
    units: list[str]
    run_ids: list[str]


class RunComparisonMissingSeries(BaseModel):
    """Requested or discovered run/metric pair the response does not plot, and why."""

    run_id: str
    variable_name: str
    descriptor: SeriesDescriptor | None = None
    reason: RunComparisonMissingReason


class RunComparisonWarning(BaseModel):
    """Structured comparison compatibility warning."""

    code: RunComparisonWarningCode
    message: str
    detail: dict[str, Any] = Field(default_factory=dict)

    @property
    def run_id(self) -> Optional[str]:
        """Compatibility accessor for legacy backend tests and callers."""
        value = self.detail.get("run_id")
        return value if isinstance(value, str) else None

    @property
    def variable_name(self) -> Optional[str]:
        """Compatibility accessor for legacy backend tests and callers."""
        value = self.detail.get("variable_name")
        return value if isinstance(value, str) else None


class RunComparisonResponse(BaseModel):
    """Backend-backed comparison payload using persisted sparse measurements."""

    series_representation: SeriesRepresentation
    request: RunComparisonRequest
    fingerprint: str
    catalog_fingerprint: str
    input_revisions: list[RunDataRevision]
    events: dict[str, list["RunEventSummary"]] = Field(default_factory=dict)
    alignment: RunComparisonAlignment
    runs: list[RunSummary]
    metrics: list[RunComparisonMetric]
    series: list[RunComparisonSeries]
    missing_series: list[RunComparisonMissingSeries]
    warnings: list[RunComparisonWarning]
    quality_filter: list[MeasurementQuality]
    quality_exclusions: list[RunQualityExclusion] = Field(default_factory=list)
    eligibility_exclusions: list[RunEligibilityExclusion] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_quality_filter(self) -> "RunComparisonResponse":
        if not self.quality_filter:
            raise ValueError("quality_filter must name at least one quality value")
        allowed = set(self.quality_filter)
        for entry in self.series:
            excluded = {point.quality for point in entry.points} - allowed
            if excluded:
                raise ValueError(
                    f"{entry.variable_name} carries qualities outside quality_filter: "
                    + ", ".join(sorted(excluded))
                )
        return self


class RunEventSummary(BaseModel):
    """Summary of a run event."""

    id: str
    event_type: str
    event_ts_utc: Optional[datetime] = None
    time_source: str
    description: Optional[str] = None
    created_at: datetime
    created_by: Optional[str] = None


class RunEventMutationResponse(RunEventSummary):
    """New event paired with the run's resulting data revision."""

    data_revision: DataRevision


class RunEventCreate(BaseModel):
    """Schema for creating a new run event."""

    event_type: str
    event_ts_utc: Optional[datetime] = None
    event_ts_raw: Optional[str] = None
    time_source: str = "manual"
    timezone: Optional[str] = None
    description: Optional[str] = None
    metadata: Optional[dict[str, Any]] = None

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
    events: list[RunEventSummary]
    total: int


class ProcessPhaseRead(BaseModel):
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

    model_config = {"populate_by_name": True}


class ProcessPhaseMutationResponse(ProcessPhaseRead):
    """Phase mutation paired with the run's resulting data revision."""

    data_revision: DataRevision


class ProcessPhaseCreate(BaseModel):
    """Schema for creating a process phase interval."""

    phase_type: str = Field(..., min_length=1, max_length=50)
    start_event_id: Optional[UUID] = None
    end_event_id: Optional[UUID] = None
    start_ts_utc: Optional[datetime] = None
    end_ts_utc: Optional[datetime] = None
    start_time_hours: Optional[float] = None
    end_time_hours: Optional[float] = None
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
    def _validate_interval(self) -> "ProcessPhaseCreate":
        if (
            self.start_event_id is None
            and self.start_ts_utc is None
            and self.start_time_hours is None
        ):
            raise ValueError(
                "process phase requires start_event_id, start_ts_utc, or start_time_hours"
            )
        _validate_phase_range(
            self.start_ts_utc,
            self.end_ts_utc,
            self.start_time_hours,
            self.end_time_hours,
        )
        return self


class ProcessPhaseUpdate(BaseModel):
    """Schema for updating a process phase interval."""

    phase_type: Optional[str] = Field(default=None, min_length=1, max_length=50)
    start_event_id: Optional[UUID] = None
    end_event_id: Optional[UUID] = None
    start_ts_utc: Optional[datetime] = None
    end_ts_utc: Optional[datetime] = None
    start_time_hours: Optional[float] = None
    end_time_hours: Optional[float] = None
    description: Optional[str] = None
    metadata: Optional[dict[str, Any]] = None

    @field_validator("phase_type")
    @classmethod
    def _normalize_phase_type(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return value
        normalized = value.strip().lower()
        if not normalized:
            raise ValueError("phase_type must not be empty")
        return normalized

    @model_validator(mode="after")
    def _validate_fields_present(self) -> "ProcessPhaseUpdate":
        if not self.model_fields_set:
            raise ValueError("at least one process phase field must be provided")
        _validate_phase_range(
            self.start_ts_utc,
            self.end_ts_utc,
            self.start_time_hours,
            self.end_time_hours,
        )
        return self


class ProcessPhaseListResponse(BaseModel):
    """List of process phases for a run."""

    run_id: str
    phases: list[ProcessPhaseRead]
    total: int


def _validate_phase_range(
    start_ts_utc: Optional[datetime],
    end_ts_utc: Optional[datetime],
    start_time_hours: Optional[float],
    end_time_hours: Optional[float],
) -> None:
    """Validate absolute and relative phase interval order."""
    if start_ts_utc is not None and end_ts_utc is not None and end_ts_utc < start_ts_utc:
        raise ValueError("end_ts_utc must be greater than or equal to start_ts_utc")
    if (
        start_time_hours is not None
        and end_time_hours is not None
        and end_time_hours < start_time_hours
    ):
        raise ValueError("end_time_hours must be greater than or equal to start_time_hours")


RunDataResponse.model_rebuild()

RunComparisonResponse.model_rebuild()
