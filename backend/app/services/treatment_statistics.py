"""Shared treatment grids and pointwise statistics."""

from bisect import bisect_left
from functools import cache
from math import ceil, floor, fsum, hypot, isnan, sqrt
from typing import TypedDict
from uuid import UUID

import numpy as np
from numpy.typing import NDArray
from scipy.stats import t

from app.schemas.run_comparison_treatments import TreatmentExclusion, TreatmentSeries
from app.services.bracketed_linear import BracketedArray

_STEPS_MINUTES = (1, 2, 5, 10, 15, 30, 60, 120, 180, 240, 360, 720, 1440)


class TreatmentValues(TypedDict):
    """Statistics from one sample across the member runs."""

    n: int
    mean: float | None
    sd: float | None
    min: float | None
    max: float | None


def treatment_values(values: list[float]) -> TreatmentValues:
    """Compute the shared mean and sample spread of available member values."""
    n = len(values)
    mean = fsum(value / n for value in values) if n else None
    return {
        "n": n,
        "mean": mean,
        "sd": hypot(*(value - mean for value in values)) / sqrt(n - 1)
        if mean is not None and n > 1
        else None,
        "min": min(values) if n > 1 else None,
        "max": max(values) if n > 1 else None,
    }


def treatment_grid(traces: list[BracketedArray], budget: int, *, assay: bool) -> list[float]:
    """Use sample times for sparse assays and a cadence-bounded grid otherwise."""
    if not traces:
        return []
    if assay:
        samples = np.unique(np.concatenate([trace.times for trace in traces]))
        if len(samples) <= budget:
            return samples.tolist()

    start = min(0.0, *(trace.times[0] for trace in traces))
    end = max(0.0, *(trace.times[-1] for trace in traces))
    cadence = max((trace.median or 0.0) for trace in traces)
    minimum = 60 * max((end - start) / (budget - 1), cadence)
    position = bisect_left(_STEPS_MINUTES, minimum)
    day = _STEPS_MINUTES[-1]
    step = _STEPS_MINUTES[position] if position < len(_STEPS_MINUTES) else day * ceil(minimum / day)
    return [
        index * step / 60 for index in range(ceil(start * 60 / step), floor(end * 60 / step) + 1)
    ]


def treatment_series(
    panel_id: str,
    treatment_id: str,
    grid: NDArray[np.float64],
    members: dict[UUID, BracketedArray],
    excluded: list[TreatmentExclusion],
) -> TreatmentSeries:
    """Reduce the available member values at each grid time to five columns."""
    line = TreatmentSeries(
        panel_id=panel_id,
        treatment_id=treatment_id,
        run_ids=list(members),
        excluded_runs=excluded,
        n=[],
        mean=[],
        sd=[],
        min=[],
        max=[],
    )
    sampled = [trace.at(grid) for trace in members.values()]
    for column in zip(*sampled, strict=True) if sampled else (() for _ in grid):
        stats = treatment_values([float(value) for value in column if not isnan(value)])
        line.n.append(stats["n"])
        line.mean.append(stats["mean"])
        line.sd.append(stats["sd"])
        line.min.append(stats["min"])
        line.max.append(stats["max"])
    return line


@cache
def t_quantile(n: int) -> float:
    """Return the two-sided 95% confidence interval's critical value for n runs."""
    return float(t.ppf(0.975, n - 1))
