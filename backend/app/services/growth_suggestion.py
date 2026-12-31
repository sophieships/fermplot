"""The suggested exponential growth window of one series and the ``rate:v1`` rate over it."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from app.core.quality import MeasurementQuality, SelectableQuality
from app.schemas.scientific_specs import (
    IntervalWindow,
    RateCalculation,
    RateParameters,
    ScalarSpecInput,
    ScientificSpecV1,
    SpecOutput,
    SpecSelection,
)
from app.services.growth_window import LN_2, GrowthWindow, growth_window
from app.services.scientific_methods import (
    Observation,
    RateScalarResult,
    ResolvedAcquisition,
    RunEvaluationInput,
    evaluate,
)

# `evaluate` checks these identities only against each other. The points are already one
# acquisition of one metric in one unit, and a log-linear rate does not depend on that unit.
_SERIES = UUID(int=0)
_SERIES_BASIS = SpecOutput(unit_id=_SERIES)


@dataclass(frozen=True, slots=True)
class SuggestionPoint:
    """One point of the series; ``value`` is None where the source reported no number."""

    time_hours: float | None
    value: float | None
    quality: MeasurementQuality


@dataclass(frozen=True, slots=True)
class GrowthSuggestion:
    """The window the search chose and the evaluator's rate over it, None without a window."""

    window: GrowthWindow
    rate: RateScalarResult | None

    @property
    def search_nonpositive_excluded(self) -> int:
        """Finite points the search skipped because a logarithm needs a positive value."""
        return self.window.nonpositive_excluded

    @property
    def starts_at_first_reading(self) -> bool:
        return self.window.starts_at_first_reading

    @property
    def doubling_time_hours(self) -> float | None:
        """Hours in which the fitted biomass doubles, None without a positive rate."""
        return doubling_time(self.rate.value if self.rate is not None else None)


def doubling_time(rate: float | None) -> float | None:
    """Return the fitted doubling time in hours for a positive log-linear rate."""
    return LN_2 / rate if rate is not None and rate > 0 else None


def suggest_growth(
    points: Sequence[SuggestionPoint],
    qualities: tuple[SelectableQuality, ...] = ("good",),
) -> GrowthSuggestion:
    """Search the points of the selected qualities for a window and evaluate the rate over it."""
    selected = [
        (point.time_hours, point.value)
        for point in points
        if point.quality in qualities and point.time_hours is not None and point.value is not None
    ]
    window = growth_window([time for time, _ in selected], [value for _, value in selected])
    if window.start_hours is None or window.end_hours is None:
        return GrowthSuggestion(window, None)
    spec = ScientificSpecV1(
        input=ScalarSpecInput(metric_id=_SERIES, source_kind="measurements"),
        selection=SpecSelection(
            window=IntervalWindow(
                kind="interval", start_hours=window.start_hours, end_hours=window.end_hours
            ),
            quality=qualities,
        ),
        calculation=RateCalculation(
            method="rate:v1",
            parameters=RateParameters(fit="log_linear", input_basis=_SERIES_BASIS),
        ),
        output=_SERIES_BASIS,
    )
    rate = evaluate(
        spec,
        RunEvaluationInput(
            run_id=_SERIES,
            acquisition=ResolvedAcquisition(_SERIES),
            values_unit_id=_SERIES,
            observations=(
                Observation(
                    origin_id=str(index),
                    acquisition_id=_SERIES,
                    quality=point.quality,
                    value=point.value,
                    time_hours=point.time_hours,
                )
                for index, point in enumerate(points)
            ),
        ),
    )
    assert isinstance(rate, RateScalarResult), "rate:v1 returns fit evidence"
    return GrowthSuggestion(window, rate)
