"""Pydantic schemas for run-centric API endpoints."""

from datetime import datetime
from typing import Annotated, Any, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, Field, ValidationInfo, field_validator, model_validator

from app.core.auth import workspace_enforcement_enabled
from app.core.timezone import validate_iana_timezone
from app.services.run_data_revisions import DataRevision, RunDataRevision

RunComparisonAlignmentMode = Literal["relative", "absolute"]
RunComparisonCompatibilityMode = Literal["warn", "strict"]
RunComparisonMissingReason = Literal["no_numeric_measurements"]
RunComparisonQuality = Literal["good", "suspect", "bad"]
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
# The status a soft-deleted run carries. Archiving is a delete as far as discovery is
# concerned, so both the run list and anything that counts runs have to skip it
# (#473 for discovery, #475 for the experiment run counts).
ARCHIVED_RUN_STATUS = "archived"
# `runs.status` carries no CHECK constraint; the vocabulary is documented on the
# model (`app/models/domain.py`, `Run.status`) and must be kept in sync here. No
# PATCH, at any role, may set `archived` — archiving is only the admin-gated
# DELETE. Restoring an archived run is an ordinary PATCH.
RunPatchStatus = Literal["draft", "running", "completed"]
MIN_SEED = -(2**63)
MAX_SEED = 2**63 - 1
DiscoveryText = Annotated[str, Field(min_length=1)]
# Series numbers that have to survive JSON encoding. Starlette serializes responses with
# `allow_nan=False`, so an infinity that reaches the encoder raises long after the
# handler succeeded -- a 500 with no route context. Rejecting it in the response model
# turns that into a loud validation error naming the field (#649).
FiniteFloat = Annotated[float, Field(allow_inf_nan=False)]
# The columns `GET /runs` will order by. An allowlist rather than a free-form column
# name: the value reaches SQL, and three of these are JSON metadata expressions rather
# than columns at all, so there is no generic mapping to fall back on. A name outside
# this set is a 422 from FastAPI's own `Literal` validation.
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
# `desc` for every field, not just the default one: every sortable column here reads
# "most first" -- newest run, longest run, last alphabetically -- and the client always
# names the direction it wants anyway.
RunSortOrder = Literal["asc", "desc"]


class RunSummary(BaseModel):
    """Summary information for a run in list views."""

    id: str
    name: str
    status: str
    data_revision: DataRevision
    timezone: Optional[str] = None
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
    # How long the run lasted, in hours. Taken from run_start/run_end when the export
    # carried absolute timestamps, and otherwise from the extent of the curated relative
    # time axis, which is all a run ingested from a CSV of elapsed hours ever has. None
    # means neither was available -- an empty run, or one whose measurements have no
    # time span yet -- and the client shows nothing rather than a zero.
    duration_hours: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)


class RunDetail(BaseModel):
    """Detailed run information including metadata."""

    id: str
    name: str
    description: Optional[str] = None
    status: str
    data_revision: DataRevision
    timezone: Optional[str] = None
    run_start_ts_utc: Optional[datetime] = None
    run_end_ts_utc: Optional[datetime] = None
    run_metadata: Optional[dict[str, Any]] = Field(default=None, alias="metadata")
    experiment_id: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    model_config = {"populate_by_name": True}


class RunUpdate(BaseModel):
    """Request body for the run PATCH route, gated at workspace scientist or above."""

    # These values are set straight onto the ORM row, so an unknown key must be a
    # 422 rather than a silently dropped field the caller believes was applied.
    # Forbidding extras is also what keeps a body-supplied owner out of the write.
    model_config = {"extra": "forbid"}

    name: Optional[Annotated[str, Field(min_length=1, max_length=255)]] = None
    description: Optional[str] = None
    status: Optional[RunPatchStatus] = None

    @field_validator("name")
    @classmethod
    def _normalize_name(cls, value: Optional[str]) -> str:
        # Runs only when the caller sent the key, so an explicit null becomes a 422
        # instead of a NOT NULL failure, and a whitespace-only rename is rejected
        # as meaningless rather than stored.
        if value is None or not value.strip():
            raise ValueError("name must be a non-blank string")
        return value.strip()

    @field_validator("status")
    @classmethod
    def _reject_null_status(cls, value: Optional[str]) -> str:
        if value is None:
            raise ValueError("status must not be null")
        return value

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


# What a metric column can report. `last` is the value at the largest curated
# `time_hours` -- the run's endpoint, which is the figure a titer column is asked for.
RunSummaryAggregation = Literal["last", "mean", "min", "max"]

# The cost bound on one summary call. Fifty is the run list's page size, so a page
# needs exactly one request and nothing on this route ever scans more than a page.
MAX_SUMMARY_RUNS = 50
# Metric columns per call. Each one is a grouped scan of the measurements table; six
# columns is already more numbers than a 1144px table can show.
MAX_SUMMARY_COLUMNS = 6
# Points in one sparkline. A 40x16 mark cannot resolve more, and the decimation keeps
# the extrema, so a longer series loses no shape.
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
    # What the series held before decimation, so the mark can say it is a summary.
    original_point_count: int = Field(ge=0)


class RunSummaryMetricValue(BaseModel):
    """One requested aggregation of one metric, for one run."""

    code: str
    aggregation: RunSummaryAggregation
    value: Optional[float] = Field(default=None, allow_inf_nan=False)
    # The unit the run's own measurements carry, which is not always the metric's
    # default: a column whose rows disagree has no single unit for its header.
    unit: Optional[str] = None


class RunSummaryEntry(BaseModel):
    """Everything the runs list shows about a run beyond its own row."""

    run_id: str
    quality: RunSummaryQuality
    # Unconfirmed metric mappings across the run's data sources. A run with no
    # measurements says "23 mappings to review" rather than showing a zero it does
    # not have.
    mappings_to_review: int = Field(ge=0)
    sparkline: Optional[RunSummarySparkline] = None
    metrics: list[RunSummaryMetricValue] = Field(default_factory=list)


class RunSummaryColumn(BaseModel):
    """A requested metric column, resolved against the metrics reference."""

    code: str
    name: str
    aggregation: RunSummaryAggregation
    # Null when the runs on this page disagree, which is a data problem the header
    # must not paper over by picking one.
    unit: Optional[str] = None


class RunSummaryMetric(BaseModel):
    """The metric the sparkline column draws, resolved once for the whole page."""

    code: str
    name: str
    unit: Optional[str] = None


class RunSummaryResponse(BaseModel):
    """Per-run quality, trend and metric aggregations for one page of the run list."""

    # Absent when no requested run carries any candidate metric, in which case the
    # sparkline column has nothing to name and is not shown.
    sparkline_metric: Optional[RunSummaryMetric] = None
    columns: list[RunSummaryColumn] = Field(default_factory=list)
    # Runs the caller cannot see are omitted rather than reported as errors: a hidden
    # run and a missing one have to be indistinguishable.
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


class RunComparisonRequest(BaseModel):
    """Request body for comparing persisted run time series."""

    run_ids: list[str] = Field(..., min_length=1, max_length=12)
    metrics: Optional[list[str]] = None
    alignment: RunComparisonAlignmentMode = "relative"
    max_points_per_series: int = Field(default=1000, ge=10, le=10000)
    quality: Optional[list[RunComparisonQuality]] = None
    event_anchor: Optional[str] = None
    phase_filter: Optional[str] = None
    requested_unit: Optional[str] = None
    compatibility_mode: RunComparisonCompatibilityMode = "warn"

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
        value: Optional[list[RunComparisonQuality]],
    ) -> Optional[list[RunComparisonQuality]]:
        if value is None:
            return None
        return list(dict.fromkeys(value))


class RunDataVariable(BaseModel):
    """Sparse time series data for a single variable within a run.

    Attributes:
        original_point_count: Stored samples before decimation, so a client can
            say how much of the series it is not seeing.
        downsampled: True when `times` holds fewer points than were stored.
    """

    variable_name: str
    variable_display_name: str
    unit: Optional[str] = None
    times: list[FiniteFloat]
    values: list[Optional[FiniteFloat]]
    original_point_count: int
    downsampled: bool = False

    @model_validator(mode="after")
    def _validate_series_lengths(self) -> "RunDataVariable":
        if len(self.times) != len(self.values):
            raise ValueError("times and values must have the same length")
        if self.times != sorted(self.times):
            raise ValueError("times must be sorted in ascending order")
        if self.original_point_count < len(self.times):
            raise ValueError("original_point_count cannot be smaller than the returned points")
        if self.downsampled != (self.original_point_count > len(self.times)):
            raise ValueError("downsampled must reflect original_point_count against times")
        return self


class RunDataResponse(BaseModel):
    """Run time-series response with global and per-variable time grids.

    Attributes:
        downsampled: True when at least one variable was decimated.
        downsample_method: Algorithm that produced the reduced series, set only
            when `downsampled` is true.
    """

    run_id: str
    run_name: str
    data_revision: DataRevision
    unified_time: list[FiniteFloat]
    variables: list[RunDataVariable]
    metadata: Optional[dict[str, Any]] = None
    downsampled: bool = False
    downsample_method: Optional[Literal["minmax"]] = None

    @model_validator(mode="after")
    def _validate_variable_times(self) -> "RunDataResponse":
        if self.unified_time != sorted(set(self.unified_time)):
            raise ValueError("unified_time must be sorted and unique")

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

    time_hours: float
    ts_utc: Optional[datetime] = None
    value: float
    quality: RunComparisonQuality


class RunComparisonSeries(BaseModel):
    """Sparse measurements for one run and one metric."""

    run_id: str
    variable_name: str
    variable_display_name: str
    unit: Optional[str] = None
    points: list[RunComparisonPoint]
    point_count: int
    original_point_count: int
    downsampled: bool = False

    @model_validator(mode="after")
    def _validate_points(self) -> "RunComparisonSeries":
        if self.point_count != len(self.points):
            raise ValueError("point_count must match points length")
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

    variable_name: str
    variable_display_name: str
    units: list[str]
    run_ids: list[str]


class RunComparisonMissingSeries(BaseModel):
    """Requested or discovered run/metric pair with no returned numeric data."""

    run_id: str
    variable_name: str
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

    request: RunComparisonRequest
    input_revisions: list[RunDataRevision]
    alignment: RunComparisonAlignment
    runs: list[RunSummary]
    metrics: list[RunComparisonMetric]
    series: list[RunComparisonSeries]
    missing_series: list[RunComparisonMissingSeries]
    warnings: list[RunComparisonWarning]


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
