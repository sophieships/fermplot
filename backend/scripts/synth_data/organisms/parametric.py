"""Shared result container, phase and event builders, and CSV group layout."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from scripts.synth_data.models import MIN_FEED_PHASE_FRACTION, Event, Phase, RunRecipe


@dataclass(frozen=True)
class CleanSimulation:
    """Clean dense process trajectory before sampling and sensor noise."""

    rows: list[dict[str, float]]
    parameters: dict[str, Any]
    truth_metrics: dict[str, float]
    balance: dict[str, Any]
    phases: list[Phase]
    events: list[Event]
    series_groups: list[dict[str, Any]]
    sample_times_h: list[float] = field(default_factory=list)
    planned_conditions: dict[str, Any] = field(default_factory=dict)
    recorded_conditions: dict[str, Any] = field(default_factory=dict)
    signatures: dict[str, Any] = field(default_factory=dict)
    assay_plan: dict[str, dict[str, Any]] = field(default_factory=dict)


def bounded(value: float, low: float, high: float) -> float:
    """Clamp a numeric value to a closed interval."""
    return max(low, min(high, value))


def round_rows(rows: list[dict[str, float]]) -> list[dict[str, float]]:
    """Round generated rows while preserving small concentrations."""
    return [{key: round(value, 6) for key, value in row.items()} for row in rows]


def default_events(recipe: RunRecipe, phase_times: dict[str, float]) -> list[Event]:
    """Build relative-time event anchors for demo ingestion."""
    events = [
        Event(event_type="inoculation", time_hours=0.0, description="Inoculation"),
        Event(
            event_type="feed_start",
            time_hours=round(recipe.feed_start_h, 3),
            description="Feed start",
        ),
    ]
    if recipe.induction_h > 0:
        events.append(
            Event(
                event_type="induction",
                time_hours=round(recipe.induction_h, 3),
                description="Production induction",
            )
        )
    if "harvest" in phase_times:
        events.append(
            Event(
                event_type="harvest",
                time_hours=round(phase_times["harvest"], 3),
                description="Harvest",
            )
        )
    return events


def default_phases(recipe: RunRecipe, production_start_h: float) -> list[Phase]:
    """Build relative process phases common to synthetic runs.

    The feed phase is the interval between feed start and the production transition; models
    that begin production at feed start would leave it empty, so the transition falls back to
    induction and then to a minimum feed ramp.
    """
    harvest_h = recipe.duration_h
    feed_start_h = min(recipe.feed_start_h, harvest_h)
    transition_h = _production_start(recipe, production_start_h, feed_start_h, harvest_h)
    return [
        Phase(
            phase_type="batch",
            start_time_hours=0.0,
            end_time_hours=round(feed_start_h, 3),
        ),
        Phase(
            phase_type="feed",
            start_time_hours=round(feed_start_h, 3),
            end_time_hours=round(transition_h, 3),
        ),
        Phase(
            phase_type="production",
            start_time_hours=round(transition_h, 3),
            end_time_hours=round(harvest_h, 3),
        ),
    ]


def _production_start(
    recipe: RunRecipe,
    requested_h: float,
    feed_start_h: float,
    harvest_h: float,
) -> float:
    """Return the first production transition that leaves the feed phase real."""
    for candidate_h in (requested_h, recipe.induction_h):
        if candidate_h > feed_start_h:
            return min(candidate_h, harvest_h)
    return min(feed_start_h + MIN_FEED_PHASE_FRACTION * harvest_h, harvest_h)


def standard_groups(
    offline: list[str],
    process: list[str],
    assay: list[str],
) -> list[dict[str, Any]]:
    """Return the CSV sampling groups (offline and assay share the sample schedule)."""
    return [
        {
            "name": "offline",
            "time_column": "Time (h)",
            "metrics": offline,
            "interval_h": 4.0,
            "noise_fraction": 0.01,
        },
        {
            "name": "process",
            "time_column": "Time (h).1",
            "metrics": process,
            "interval_h": 0.25,
            "noise_fraction": 0.002,
        },
        {
            "name": "assay",
            "time_column": "Time (h).2",
            "metrics": assay,
            "interval_h": 8.0,
            "noise_fraction": 0.015,
        },
    ]
