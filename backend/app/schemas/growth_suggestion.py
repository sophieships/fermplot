"""The unstored growth window and rate suggested for one run."""

from typing import Literal
from uuid import UUID

from pydantic import Field

from app.core.quality import SelectableQuality
from app.schemas.common import Closed, ResponseModel, Revision
from app.schemas.series import AcquisitionRead


class SuggestionMetric(Closed):
    """The catalogue metric a suggestion reads."""

    id: UUID
    code: str
    name: str


class SuggestionCandidate(Closed, ResponseModel):
    """One metric, or one series of the chosen metric, the caller must choose between."""

    metric: SuggestionMetric
    acquisition: AcquisitionRead | None = None
    unit: str | None = None


class SuggestionWindow(Closed):
    """Closed bounds of the chosen window on the run's own clock."""

    start_hours: float
    end_hours: float
    starts_at_first_reading: bool


class SuggestionRate(Closed, ResponseModel):
    """The ``rate:v1`` log-linear result over the window; only outcome ``value`` has a value."""

    value: float | None
    unit: Literal["1/h"] = "1/h"
    doubling_time_hours: float | None
    r_squared: float | None
    n: int = Field(ge=0)
    standard_error: float | None
    outcome: Literal["value", "missing", "incompatible", "ambiguous"]
    reason: str | None


class SuggestionAccounting(Closed):
    """Where the evaluator put every point of the series; each is in one bucket."""

    quality_excluded: int = Field(ge=0)
    missing_value: int = Field(ge=0)
    untimed: int = Field(ge=0)
    outside_window: int = Field(ge=0)
    non_finite: int = Field(ge=0)
    included: int = Field(ge=0)
    nonpositive: int = Field(ge=0)


class GrowthSuggestionRead(Closed, ResponseModel):
    """A suggested growth window and rate, or why the run has none.

    ``window``, ``rate`` and ``accounting`` are set only when ``outcome`` is ``suggested``;
    ``candidates`` only when it asks for a choice. ``available_metrics`` lists the
    metrics that hold a usable number on the run. ``message`` explains an empty default search.
    """

    run_id: UUID
    data_revision: Revision
    quality: tuple[SelectableQuality, ...]
    evaluator_version: int
    available_metrics: list[SuggestionMetric]
    outcome: Literal[
        "suggested",
        "no_window",
        "search_budget_exceeded",
        "no_biomass_metric",
        "metric_choice_required",
        "series_choice_required",
        "log_unit_incompatible",
    ]
    message: str | None = None
    metric: SuggestionMetric | None = None
    acquisition: AcquisitionRead | None = None
    unit: str | None = None
    candidates: list[SuggestionCandidate] = Field(default_factory=list)
    window: SuggestionWindow | None = None
    rate: SuggestionRate | None = None
    accounting: SuggestionAccounting | None = None
    search_nonpositive_excluded: int | None = Field(default=None, ge=0)
