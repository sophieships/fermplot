"""Closed typed scientific query requests, bounded results and refusal diagnostics."""

import math
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_validator

from app.schemas.prepared_study import (
    PreparedCell,
    PreparedResponse,
    PreparedSpec,
    PreparedStudy,
    PreparedTotals,
)
from app.schemas.runs import (
    MeasurementQuality,
    ProcessPhaseRead,
    RunComparisonMissingReason,
    RunEventSummary,
)
from app.schemas.series import (
    ObservationOrigin,
    SeriesDescriptor,
    SeriesFrame,
    SeriesRepresentation,
    SeriesView,
)

QueryKind = Literal["series", "responses", "table"]

REQUEST_BYTES = 64 * 1024
PAYLOAD_BYTES = 5 * 1024**2
ELIGIBLE_OBSERVATION_CEILING = 1_000_000
# The 10 s scientific transaction budget plus serialization headroom; a caller that
# never releases its slot frees it at this expiry rather than holding it forever.
ADMISSION_TTL_SECONDS = 30
SERIES_RUN_LIMIT = 12
SERIES_METRIC_LIMIT = 8
SERIES_DISCOVERED_LIMIT = 48
SERIES_MIN_POINT_BUDGET = 4
SERIES_MAX_POINT_BUDGET = 2_000
SERIES_DEFAULT_POINT_BUDGET = 1_000
SERIES_RETAINED_POINT_LIMIT = 48_000
PREPARED_HOME_RUN_LIMIT = 500
PREPARED_REFERENCE_RUN_LIMIT = 12
PREPARED_RESPONSE_LIMIT = 12
PAGE_DEFAULT = 50
PAGE_MAX = 200
# Outer bounds that keep an unbounded list out of an IN query. The budget ceilings above
# are lower and refuse with the limit, the requested amount and the allowance, so these
# only reject a selection no caller could mean.
SELECTION_MAX_RUNS = 512
SELECTION_MAX_METRICS = 64
SELECTION_MAX_RESPONSES = 64

RefusedLimit = Literal[
    "request_bytes",
    "payload_bytes",
    "series_runs",
    "series_metrics",
    "series_acquisitions",
    "series_point_budget",
    "series_discovered",
    "series_retained_points",
    "eligible_observations",
    "prepared_home_runs",
    "prepared_reference_runs",
    "prepared_responses",
    "prepared_page",
]


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SeriesQuery(_Closed):
    """Explicit ordered runs, metric UUIDs and optional acquisition bindings."""

    kind: Literal["series"]
    series_representation: SeriesRepresentation
    run_ids: list[UUID] = Field(min_length=1, max_length=SELECTION_MAX_RUNS)
    metric_ids: list[UUID] | None = Field(default=None, max_length=SELECTION_MAX_METRICS)
    acquisition_ids: list[UUID] | None = Field(default=None, max_length=SELECTION_MAX_RUNS)
    alignment: Literal["relative", "absolute"] = "relative"
    event_anchor: str | None = Field(default=None, min_length=1, max_length=120)
    phase_filter: str | None = Field(default=None, min_length=1, max_length=120)
    start_hours: float | None = None
    end_hours: float | None = None
    quality: list[MeasurementQuality] | None = Field(default=None, min_length=1)
    point_budget: int = SERIES_DEFAULT_POINT_BUDGET
    include_events: bool = False
    include_phases: bool = False

    @model_validator(mode="after")
    def _validate_selection(self) -> "SeriesQuery":
        """Reject repeated identities, an inverted interval and a non-finite bound."""
        for values in (self.run_ids, self.metric_ids, self.acquisition_ids, self.quality):
            if values is not None and len(values) != len(set(values)):
                raise ValueError("Selection identities must be unique")
        for name, bound in (("start_hours", self.start_hours), ("end_hours", self.end_hours)):
            if bound is not None and not math.isfinite(bound):
                raise ValueError(f"{name} must be finite")
        if (
            self.start_hours is not None
            and self.end_hours is not None
            and self.start_hours > self.end_hours
        ):
            raise ValueError("start_hours must be less than or equal to end_hours")
        return self


class PreparedQuery(_Closed):
    """Explicit study, response and run selection shared by response and table reads."""

    experiment_id: UUID
    response_ids: list[UUID] | None = Field(
        default=None, min_length=1, max_length=SELECTION_MAX_RESPONSES
    )
    run_ids: list[UUID] | None = Field(default=None, min_length=1, max_length=SELECTION_MAX_RUNS)
    reference_run_ids: list[UUID] = Field(
        default_factory=list, max_length=SELECTION_MAX_RESPONSES
    )
    limit: int = PAGE_DEFAULT
    offset: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _validate_selection(self) -> "PreparedQuery":
        """Reject repeated run, reference and response identities before visibility."""
        for values in (self.run_ids, self.reference_run_ids, self.response_ids):
            if values is not None and len(values) != len(set(values)):
                raise ValueError("Selection identities must be unique")
        return self


class ResponsesQuery(PreparedQuery):
    """Retained scalar cells for an explicit cohort, without design columns."""

    kind: Literal["responses"]


class TableQuery(PreparedQuery):
    """One approved matrix page with its planned context columns."""

    kind: Literal["table"]
    sort_response_id: UUID | None = None
    direction: Literal["asc", "desc"] = "asc"


ScientificQuery = Annotated[
    SeriesQuery | ResponsesQuery | TableQuery,
    Field(discriminator="kind"),
]


class QueryRefusal(_Closed):
    """One exceeded ceiling, with the requested amount and the effective allowance."""

    limit: RefusedLimit
    requested: int
    allowed: int


class QueryLimits(_Closed):
    """The effective ceilings this query kind is admitted under."""

    request_bytes: int = REQUEST_BYTES
    payload_bytes: int = PAYLOAD_BYTES
    statement_timeout_ms: int
    transaction_timeout_ms: int
    lock_timeout_ms: int
    runs: int
    metrics: int | None = None
    discovered_series: int | None = None
    point_budget_range: tuple[int, int] | None = None
    retained_points: int | None = None
    eligible_observations: int | None = None
    reference_runs: int | None = None
    responses: int | None = None
    page_limit: int | None = None


class SeriesEstimate(_Closed):
    """Bounded discovery counts taken without extracting a single observation.

    ``metrics`` is the number of requested metric UUIDs, or ``None`` when the query did
    not restrict them. ``projected_retained_points`` sums each discovered series' own
    eligible count capped at the point budget, and is ``None`` once the series ceiling
    itself is exceeded.
    """

    runs: int
    metrics: int | None
    discovered_series: int
    eligible_observations: int
    eligible_observations_over_ceiling: bool
    point_budget: int
    projected_retained_points: int | None


class PreparedEstimate(_Closed):
    """Complete selected-cohort counts taken before any page is projected."""

    home_runs: int
    reference_runs: int
    responses: int
    page_limit: int


class QueryEstimateResponse(_Closed):
    """Effective limits, bounded counts and every refusal the query would raise."""

    schema_version: Literal[1] = 1
    kind: QueryKind
    admissible: bool
    limits: QueryLimits
    series: SeriesEstimate | None = None
    prepared: PreparedEstimate | None = None
    refusals: list[QueryRefusal] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_admissibility(self) -> "QueryEstimateResponse":
        """Keep the verdict and its diagnostics from disagreeing."""
        if self.admissible != (not self.refusals):
            raise ValueError("An admissible estimate carries no refusals")
        return self


class QuerySeries(_Closed):
    """Sparse ordered observations of one native series with equal-length coordinates."""

    descriptor: SeriesDescriptor
    run_id: UUID
    variable_name: str
    variable_display_name: str
    unit: str | None
    observation_origins: list[ObservationOrigin]
    times: list[float]
    timestamps: list[datetime | None]
    values: list[float]
    qualities: list[MeasurementQuality]
    gap_after: list[bool]
    median_interval_hours: float | None
    original_point_count: int = Field(ge=0)
    retained_point_count: int = Field(ge=0)
    excluded_point_count: int = Field(ge=0)
    frame: SeriesFrame
    anchor_event_type: str | None

    @computed_field
    @property
    def series_id(self) -> str:
        """Identify the acquisition and complete scientific view of this sequence."""
        return self.descriptor.series_id()

    @model_validator(mode="after")
    def _validate_coordinates(self) -> "QuerySeries":
        """Refuse a series whose coordinates or counts do not correspond."""
        lengths = {
            len(self.observation_origins),
            len(self.times),
            len(self.timestamps),
            len(self.values),
            len(self.qualities),
            len(self.gap_after),
            self.retained_point_count,
        }
        if len(lengths) != 1:
            raise ValueError("Every series coordinate must have the same length")
        if self.original_point_count != self.retained_point_count + self.excluded_point_count:
            raise ValueError("Retained and excluded points must account for the original count")
        if self.times != sorted(self.times):
            raise ValueError("points must be sorted by time_hours")
        return self


class QueryMissingSeries(_Closed):
    """One discovered or requested run/metric pair the response does not carry, and why."""

    run_id: UUID
    variable_name: str
    descriptor: SeriesDescriptor | None
    reason: RunComparisonMissingReason


class QueryDiagnostic(_Closed):
    """One structured selection or compatibility fact about the prepared series."""

    code: str
    message: str
    detail: dict = Field(default_factory=dict)


class QueryRevision(_Closed):
    """One consumed run and its canonical scientific revision."""

    run_id: UUID
    data_revision: str


class QueryRunContext(_Closed):
    """One consumed run and the exact coordinate view its series were read in."""

    run_id: UUID
    origin_ts_utc: datetime | None
    origin_kind: str | None
    view: SeriesView


class SeriesQueryResult(_Closed):
    """Closed detached series payload with the exact inputs it consumed."""

    schema_version: Literal[1] = 1
    kind: Literal["series"]
    series_representation: SeriesRepresentation
    query: SeriesQuery
    limits: QueryLimits
    catalog_fingerprint: str = Field(pattern="^[0-9a-f]{64}$")
    catalogue_epoch: str
    input_revisions: list[QueryRevision]
    runs: list[QueryRunContext]
    reduction_algorithm: Literal["minmax"]
    reduction_version: int
    point_budget: int
    discovered_series: int = Field(ge=0)
    original_point_count: int = Field(ge=0)
    retained_point_count: int = Field(ge=0)
    excluded_point_count: int = Field(ge=0)
    series: list[QuerySeries]
    missing_series: list[QueryMissingSeries]
    diagnostics: list[QueryDiagnostic]
    quality_filter: list[MeasurementQuality]
    events: dict[UUID, list[RunEventSummary]] | None = None
    phases: dict[UUID, list[ProcessPhaseRead]] | None = None


class RecomputeCommand(_Closed):
    """The explicit scientist command that would refresh every uncomputed or stale cell."""

    operation: Literal["experiment.responses.recompute"] = "experiment.responses.recompute"
    method: Literal["POST"] = "POST"
    path: str
    required_role: Literal["scientist"] = "scientist"
    run_ids: list[UUID]
    spec_version_ids: list[UUID]


class ResponsesRow(_Closed):
    """One consumed run and its retained cells, without planned design context."""

    id: UUID
    name: str
    data_revision: str
    archived: bool
    membership: Literal["home", "reference"]
    reference_label: str | None
    cells: list[PreparedCell]


class ResponsesQueryResult(_Closed):
    """Retained scalar cells only; a miss is reported, never computed or queued."""

    schema_version: Literal[1] = 1
    kind: Literal["responses"]
    query: ResponsesQuery
    limits: QueryLimits
    experiment_id: UUID
    experiment_name: str
    record_revision: str
    context_revision: str
    catalogue_epoch: str
    active_plan_id: UUID | None
    active_plan_digest: str | None
    cohort_complete: bool
    over_capacity: bool
    totals: PreparedTotals
    responses: list[PreparedResponse]
    specs: list[PreparedSpec]
    rows: list[ResponsesRow]
    recompute: RecomputeCommand | None = None


class TableQueryResult(_Closed):
    """One approved matrix page and the command that would refresh its misses."""

    schema_version: Literal[1] = 1
    kind: Literal["table"]
    query: TableQuery
    limits: QueryLimits
    matrix: PreparedStudy
    recompute: RecomputeCommand | None = None


ScientificQueryResult = Annotated[
    SeriesQueryResult | ResponsesQueryResult | TableQueryResult,
    Field(discriminator="kind"),
]
