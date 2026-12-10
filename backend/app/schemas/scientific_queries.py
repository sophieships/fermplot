"""Closed typed scientific query requests, bounded results and refusal diagnostics."""

import math
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import ConfigDict, Field, computed_field, model_validator

from app.core.listing import MAX_OFFSET
from app.core.payload_limits import SCIENTIFIC_PAYLOAD_BYTES as PAYLOAD_BYTES
from app.core.quality import MeasurementQuality
from app.schemas._series_coordinates import validate_series_coordinates
from app.schemas.choice_coverage import NotAChoice, choice_bearing
from app.schemas.common import (
    Closed,
    Digest,
    JsonInteger,
    ResponseModel,
    StrictNumber,
    allow_omitted_response_fields,
)
from app.schemas.ph_calibration import ReadingNotes
from app.schemas.prepared_study import (
    MatrixControls,
    PreparedCell,
    PreparedResponse,
    PreparedSpec,
    PreparedStudy,
    PreparedTotals,
)
from app.schemas.runs import (
    ProcessPhaseRead,
    RunComparisonMissingReason,
    RunEventSummary,
)
from app.schemas.series import (
    EventAlignment,
    EventKindCode,
    EventOccurrence,
    ObservationOrigin,
    SeriesDescriptor,
    SeriesFrame,
    SeriesRepresentation,
    SeriesView,
)

QueryKind = Literal["series", "responses", "table"]

REQUEST_BYTES = 64 * 1024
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


@choice_bearing()
class SeriesQuery(Closed, ResponseModel):
    """Explicit ordered runs, metric UUIDs and optional acquisition bindings."""

    model_config = ConfigDict(
        json_schema_extra=allow_omitted_response_fields("event_anchor_kind", "occurrence")
    )

    kind: Annotated[Literal["series"], NotAChoice("Selects the series read operation.")]
    series_representation: Annotated[
        SeriesRepresentation, NotAChoice("Identifies the series wire format.")
    ]
    run_ids: list[UUID] = Field(min_length=1, max_length=SELECTION_MAX_RUNS)
    metric_ids: list[UUID] | None = Field(
        default=None, min_length=1, max_length=SELECTION_MAX_METRICS
    )
    acquisition_ids: list[UUID] | None = Field(default=None, max_length=SELECTION_MAX_RUNS)
    alignment: Literal["relative", "absolute"] = "relative"
    event_anchor: str | None = Field(default=None, min_length=1, max_length=120)
    event_anchor_kind: EventKindCode | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    occurrence: EventOccurrence | None = Field(default=None, exclude_if=lambda value: value is None)
    phase_filter: str | None = Field(default=None, min_length=1, max_length=120)
    start_hours: StrictNumber | None = None
    end_hours: StrictNumber | None = None
    quality: list[MeasurementQuality] | None = Field(default=None, min_length=1)
    point_budget: JsonInteger = SERIES_DEFAULT_POINT_BUDGET
    include_events: bool = False
    include_phases: bool = False

    @model_validator(mode="after")
    def _validate_selection(self) -> "SeriesQuery":
        """Reject repeated identities, an inverted interval and a non-finite bound."""
        if self.event_anchor is not None and self.event_anchor_kind is not None:
            raise ValueError("Select just one event anchor")
        if self.occurrence is not None and self.event_anchor_kind is None:
            raise ValueError("occurrence requires event_anchor_kind")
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


class PreparedQuery(Closed):
    """Explicit study, response and run selection shared by response and table reads."""

    experiment_id: UUID
    response_ids: list[UUID] | None = Field(
        default=None, min_length=1, max_length=SELECTION_MAX_RESPONSES
    )
    run_ids: list[UUID] | None = Field(default=None, min_length=1, max_length=SELECTION_MAX_RUNS)
    reference_run_ids: list[UUID] = Field(default_factory=list, max_length=SELECTION_MAX_RESPONSES)
    limit: Annotated[
        JsonInteger, NotAChoice("Sets the page size. A KPI requires the full selected cohort.")
    ] = PAGE_DEFAULT
    offset: Annotated[
        JsonInteger, NotAChoice("Pages the input. A KPI requires the full selected cohort.")
    ] = Field(default=0, ge=0, le=MAX_OFFSET)

    @model_validator(mode="after")
    def _validate_selection(self) -> "PreparedQuery":
        """Reject repeated run, reference and response identities before visibility."""
        for values in (self.run_ids, self.reference_run_ids, self.response_ids):
            if values is not None and len(values) != len(set(values)):
                raise ValueError("Selection identities must be unique")
        return self


class ResponsesQuery(PreparedQuery, ResponseModel):
    """Retained scalar cells for an explicit cohort, without design columns."""

    kind: Literal["responses"]


class TableQuery(PreparedQuery, MatrixControls, ResponseModel):
    """One approved matrix page with its planned context columns."""

    kind: Annotated[Literal["table"], NotAChoice("Identifies the input query format.")]
    sort_response_id: Annotated[
        UUID | None, NotAChoice("Orders input rows without changing the KPI cohort.")
    ] = None
    direction: Annotated[
        Literal["asc", "desc"], NotAChoice("Orders input rows without changing the KPI cohort.")
    ] = "asc"


ScientificQuery = Annotated[
    SeriesQuery | ResponsesQuery | TableQuery,
    Field(discriminator="kind"),
]


class QueryRefusal(Closed):
    """One exceeded ceiling, with the requested amount and the effective allowance."""

    limit: RefusedLimit
    requested: int
    allowed: int


class QueryLimits(Closed, ResponseModel):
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


class SeriesEstimate(Closed):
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


class PreparedEstimate(Closed):
    """Complete selected-cohort counts taken before any page is projected."""

    home_runs: int
    reference_runs: int
    responses: int
    page_limit: int


class QueryEstimateResponse(Closed, ResponseModel):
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


class QuerySeries(Closed):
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
    reading_notes: Annotated[
        ReadingNotes, NotAChoice("Reports advisory evidence by returned point index.")
    ] = Field(default_factory=dict, exclude_if=lambda notes: not notes)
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
        validate_series_coordinates(self)
        return self


class QueryMissingSeries(Closed):
    """One discovered or requested run/metric pair the response does not carry, and why."""

    run_id: UUID
    variable_name: str
    descriptor: SeriesDescriptor | None
    reason: RunComparisonMissingReason


class QueryDiagnostic(Closed, ResponseModel):
    """One structured selection or compatibility fact about the prepared series."""

    code: str
    message: str
    detail: dict[str, object] = Field(default_factory=dict)


class QueryRevision(Closed):
    """One consumed run and its canonical scientific revision."""

    run_id: UUID
    data_revision: str


class CompareCapture(Closed):
    """The scientific inputs and applied event alignment displayed when Compare was saved."""

    input_revisions: list[QueryRevision] = Field(min_length=1, max_length=SERIES_RUN_LIMIT)
    catalog_fingerprint: Digest
    event_alignment: EventAlignment


class QueryRunContext(Closed):
    """One consumed run and the exact coordinate view its series were read in."""

    run_id: UUID
    origin_ts_utc: datetime | None
    origin_kind: str | None
    view: SeriesView


class SeriesQueryResult(Closed, ResponseModel):
    """Closed detached series payload with the exact inputs it consumed."""

    schema_version: Literal[1] = 1
    kind: Literal["series"]
    series_representation: SeriesRepresentation
    query: SeriesQuery
    limits: QueryLimits
    catalog_fingerprint: Digest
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


class RecomputeCommand(Closed, ResponseModel):
    """The explicit scientist command that would refresh every uncomputed or stale cell."""

    operation: Literal["experiment.responses.recompute"] = "experiment.responses.recompute"
    method: Literal["POST"] = "POST"
    path: str
    required_role: Literal["scientist"] = "scientist"
    run_ids: list[UUID]
    spec_version_ids: list[UUID]


class ResponsesRow(Closed):
    """One consumed run and its retained cells, without planned design context."""

    id: UUID
    name: str
    data_revision: str
    archived: bool
    membership: Literal["home", "reference"]
    reference_label: str | None
    cells: list[PreparedCell]


class ResponsesQueryResult(Closed, ResponseModel):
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


class TableQueryResult(Closed, ResponseModel):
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
