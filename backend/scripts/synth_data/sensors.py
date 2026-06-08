"""Sampling and deterministic sensor-noise helpers."""

from __future__ import annotations

import numpy as np

from scripts.synth_data.models import SamplePoint


def sample_metric(
    rows: list[dict[str, float]],
    metric: str,
    interval_h: float,
    *,
    seed: int,
    noise_fraction: float,
) -> list[SamplePoint]:
    """Sample a dense metric at a fixed interval with deterministic noise."""
    rng = np.random.default_rng(seed + sum(ord(char) for char in metric))
    next_time = 0.0
    sampled: list[SamplePoint] = []
    previous_value: float | None = None
    for row in rows:
        time_h = row["Time (h)"]
        if time_h + 1e-9 < next_time:
            continue
        value = row[metric]
        noise_scale = max(abs(value) * noise_fraction, noise_fraction)
        noisy = value + float(rng.normal(0.0, noise_scale))
        if _cannot_be_negative(metric):
            noisy = max(0.0, noisy)
        if _is_cumulative(metric) and previous_value is not None:
            noisy = max(previous_value, noisy)
        previous_value = noisy
        sampled.append(SamplePoint(time_h=round(time_h, 3), value=round(noisy, 5)))
        next_time += interval_h
    return sampled


def _cannot_be_negative(metric: str) -> bool:
    """Return True for metrics where sensor noise should not cross below zero."""
    # Heuristic substring match: every physically non-negative metric the
    # simulators emit contains one of these tokens. Broad tokens like "od" also
    # catch "Product"/"Productivity" (also non-negative), which is intended. Add
    # a token when introducing a new metric that must stay >= 0.
    lower = metric.lower()
    tokens = [
        "od",
        "density",
        "weight",
        "delivered",
        "concentration",
        "product",
        "productivity",
        "yield",
        "glucose",
        "glycerol",
        "methanol",
        "ethanol",
        "acetate",
        "lactate",
        "ammonia",
        "glutamine",
        "glutamate",
        "osmolality",
        "ivcd",
        "diameter",
        "protease",
        "foam",
        "viscosity",
        "penicillin",
        "cer",
        "our",
        "agitation",
        "do ",
        "do (",
        "viability",
    ]
    return any(token in lower for token in tokens)


def _is_cumulative(metric: str) -> bool:
    """Return True for emitted metrics that should be monotonic after noise."""
    lower = metric.lower()
    return "delivered" in lower
