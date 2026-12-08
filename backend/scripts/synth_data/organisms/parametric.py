"""Shared result container, phase and event builders, and CSV group layout."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from scripts.synth_data.models import MIN_FEED_PHASE_FRACTION, Event, EventType, Phase, RunRecipe
from scripts.synth_data.organisms.chemistry import INLET_FLOW_COLUMN, INLET_OXYGEN_COLUMN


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


def default_events(
    recipe: RunRecipe,
    *,
    feed_start_h: float,
    production_start_h: float | None,
    production_description: str = "Production induction",
    production_event_type: EventType = "induction",
) -> list[Event]:
    """Build elapsed-time anchors from the resolved reactor transition schedule."""
    events = [Event(event_type="inoculation", time_hours=0.0, description="Inoculation")]
    for event_type, time_h, description in (
        ("feed_start", feed_start_h, "Feed start"),
        (production_event_type, production_start_h, production_description),
        ("harvest", recipe.duration_h, "Harvest"),
    ):
        if time_h is not None and 0 <= time_h <= recipe.duration_h:
            events.append(
                Event(event_type=event_type, time_hours=round(time_h, 3), description=description)
            )
    return sorted(events, key=lambda event: event.time_hours)


def default_phases(
    recipe: RunRecipe, production_start_h: float | None, *, feed_start_h: float
) -> list[Phase]:
    """Build nonempty operational phases from resolved feed and production transitions.

    Production can coincide with or precede feeding. Omit the empty feed phase rather
    than inventing a later production transition to force three phases.
    """
    harvest_h = recipe.duration_h
    if production_start_h is None:
        production_start_h = feed_start_h + MIN_FEED_PHASE_FRACTION * harvest_h
    transition_h = min(max(production_start_h, 0.0), harvest_h)
    feed_h = min(max(feed_start_h, 0.0), transition_h)
    return [
        Phase(phase_type=kind, start_time_hours=round(start, 3), end_time_hours=round(end, 3))
        for kind, start, end in (
            ("batch", 0.0, feed_h),
            ("feed", feed_h, transition_h),
            ("production", transition_h, harvest_h),
        )
        if round(end, 3) > round(start, 3)
    ]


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
            "metrics": [
                *process,
                INLET_FLOW_COLUMN,
                INLET_OXYGEN_COLUMN,
                "O2 (%)",
                "CO2 (%)",
                "OUR (mmol/L*hr)",
                "CER (mmol/L*hr)",
            ],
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
