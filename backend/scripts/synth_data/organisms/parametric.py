"""Shared parametric simulators for company-history synthetic processes."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from scripts.synth_data.models import MIN_FEED_PHASE_FRACTION, Event, Phase, RunRecipe


@dataclass(frozen=True)
class CleanSimulation:
    """Clean dense process trajectory before sampling and sensor noise."""

    rows: list[dict[str, float]]
    parameters: dict[str, float | str]
    truth_metrics: dict[str, float]
    balance: dict[str, float | dict[str, float]]
    phases: list[Phase]
    events: list[Event]
    series_groups: list[dict[str, Any]]


def logistic(time_h: float, midpoint_h: float, width_h: float) -> float:
    """Return a stable logistic transition between 0 and 1."""
    exponent = max(-60.0, min(60.0, -(time_h - midpoint_h) / max(width_h, 1e-9)))
    return 1.0 / (1.0 + math.exp(exponent))


def shifted_logistic(time_h: float, midpoint_h: float, width_h: float) -> float:
    """Return a logistic trend normalized to start at 0 when time is 0."""
    start = logistic(0.0, midpoint_h, width_h)
    current = logistic(time_h, midpoint_h, width_h)
    return bounded((current - start) / max(1.0 - start, 1e-9), 0.0, 1.0)


def bell(time_h: float, center_h: float, width_h: float) -> float:
    """Return a Gaussian-like bell-shaped trend."""
    return math.exp(-0.5 * ((time_h - center_h) / max(width_h, 1e-9)) ** 2)


def bounded(value: float, low: float, high: float) -> float:
    """Clamp a numeric value to a closed interval."""
    return max(low, min(high, value))


def round_rows(rows: list[dict[str, float]]) -> list[dict[str, float]]:
    """Round generated rows while preserving small concentrations."""
    rounded: list[dict[str, float]] = []
    for row in rows:
        rounded.append({key: round(value, 6) for key, value in row.items()})
    return rounded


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

    The three phases are contiguous, so the feed phase is whatever lies between
    feed start and the production transition. Models that begin production at
    feed start (CHO, yeast, Bacillus, Penicillium) would leave that interval
    empty, which is what made corpus runs report a zero-length feed phase, so
    the transition falls back to induction and then to a minimum feed ramp.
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
    """Return dynamic CSV sampling groups."""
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


def process_noise(recipe: RunRecipe, scale: float = 1.0) -> tuple[float, float, float, float]:
    """Return deterministic run-level modifiers."""
    rng = np.random.default_rng(recipe.seed)
    productivity = float(rng.normal(1.0, 0.08 * scale))
    growth = float(rng.normal(1.0, 0.06 * scale))
    oxygen = float(rng.normal(1.0, 0.05 * scale))
    operator = float(rng.normal(1.0, 0.025 * scale))
    if recipe.anomaly_profile == "underperforming":
        productivity *= float(rng.uniform(0.45, 0.72))
    elif recipe.anomaly_profile == "process_development":
        productivity *= float(rng.uniform(0.82, 1.12))
    return productivity, growth, oxygen, operator
