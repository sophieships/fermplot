"""Pydantic schemas for the runs list summary: quality, trend and metric columns."""

from typing import Literal, NamedTuple, Optional

from pydantic import BaseModel, Field

from app.schemas.choice_coverage import choice_bearing
from app.schemas.common import FiniteFloat, ResponseModel

RunSummaryAggregation = Literal["last", "mean", "min", "max"]
RunSummaryUnavailableReason = Literal[
    "multiple_series", "no_eligible_series", "no_numeric_measurements", "import_gap"
]

# Equal to the run list's page size, so a page needs exactly one request.
MAX_SUMMARY_RUNS = 50
MAX_SUMMARY_COLUMNS = 6
SPARKLINE_MAX_POINTS = 40


@choice_bearing()
class RunSummaryColumnSelection(NamedTuple):
    """The metric and aggregation parsed from a run-list summary column."""

    code: str
    aggregation: RunSummaryAggregation


class RunSummaryQuality(BaseModel):
    """Curated measurement counts for one run, by quality flag."""

    good: int = Field(ge=0)
    suspect: int = Field(ge=0)
    bad: int = Field(ge=0)


class RunSummarySparkline(BaseModel):
    """One run's headline-metric trend, decimated for a 40x16 mark."""

    times: list[FiniteFloat]
    values: list[FiniteFloat]
    original_point_count: int = Field(ge=0)


class RunSummaryMetricValue(ResponseModel):
    """One requested aggregation of one metric, for one run."""

    code: str
    aggregation: RunSummaryAggregation
    series_count: int = Field(default=0, ge=0)
    unavailable_reason: RunSummaryUnavailableReason | None = None
    excluded_observation_count: int = Field(default=0, ge=0)
    skipped_readings: int = Field(default=0, ge=0, exclude_if=lambda v: not v)
    value: Optional[FiniteFloat] = None
    unit: Optional[str] = None
    tie_count: Optional[int] = Field(
        default=None,
        ge=0,
        description=(
            "On `last` values only: the number of usable (good or suspect) readings at the "
            "series' final usable time; above 1, `value` is null because the final value is "
            "tied. Null for other aggregations and when no single series applies."
        ),
    )


class RunSummaryEntry(ResponseModel):
    """Everything the runs list shows about a run beyond its own row."""

    run_id: str
    quality: RunSummaryQuality
    mappings_to_review: int = Field(ge=0)
    sparkline: Optional[RunSummarySparkline] = None
    sparkline_series_count: int = Field(default=0, ge=0)
    sparkline_unavailable_reason: RunSummaryUnavailableReason | None = None
    metrics: list[RunSummaryMetricValue] = Field(default_factory=list)


class RunSummaryColumn(ResponseModel):
    """A requested metric column, resolved against the metrics reference."""

    code: str
    name: str
    aggregation: RunSummaryAggregation
    unit: Optional[str] = None


class RunSummaryMetric(ResponseModel):
    """The metric the sparkline column draws, resolved once for the whole page."""

    code: str
    name: str
    unit: Optional[str] = None


class RunSummaryResponse(ResponseModel):
    """Per-run quality, trend and metric aggregations for one page of the run list."""

    sparkline_metric: Optional[RunSummaryMetric] = None
    columns: list[RunSummaryColumn] = Field(default_factory=list)
    # Hidden runs are omitted, not reported: hidden and missing must be indistinguishable.
    runs: list[RunSummaryEntry] = Field(default_factory=list)
