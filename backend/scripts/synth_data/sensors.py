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
    for row in rows:
        time_h = row["Time (h)"]
        if time_h + 1e-9 < next_time:
            continue
        value = row[metric]
        noise_scale = max(abs(value) * noise_fraction, noise_fraction)
        noisy = value + float(rng.normal(0.0, noise_scale))
        sampled.append(SamplePoint(time_h=round(time_h, 3), value=round(noisy, 5)))
        next_time += interval_h
    return sampled
