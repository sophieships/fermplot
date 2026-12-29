"""Unit means, centering, and conversions between analysis and reporting scales."""

import math
from collections.abc import Sequence

import numpy as np


def reported_exp(value: float) -> float:
    """Back-transform a log estimate or bound to a positive, finite binary64 value.

    Raises:
        OverflowError: The result overflows or rounds to zero.
    """
    result = math.exp(value)
    if not 0 < result < math.inf:
        raise OverflowError("math range error")
    return result


def response_origin(values: np.ndarray) -> float:
    """Choose the point in the response range closest to zero."""
    return max(float(values.min()), min(0.0, float(values.max())))


def unit_mean(group: Sequence[float], *, log_scale: bool) -> float:
    """Compute an order-independent unit mean on the analysis scale."""
    values = (
        [math.log(value) for value in group] if log_scale else [float(value) for value in group]
    )
    if len(values) == 1 or len(set(values)) == 1:
        return values[0]
    return math.fsum(values) / len(values)


def reported_mean(units: Sequence[Sequence[float]], *, log_scale: bool) -> float:
    """Average unit means on the analysis scale and convert to the reporting scale."""
    flat = [float(value) for group in units for value in group]
    if len(set(flat)) == 1:
        return flat[0]
    means = [unit_mean(group, log_scale=log_scale) for group in units]
    average = means[0] if len(means) == 1 else math.fsum(means) / len(means)
    return reported_exp(average) if log_scale else average


class UnitMeans:
    """Analysis-scale unit means centered at the response origin."""

    def __init__(self, groups: Sequence[Sequence[float]], *, log_scale: bool) -> None:
        self.reported = [unit_mean(group, log_scale=log_scale) for group in groups]
        values = np.array(self.reported, dtype=float)
        self.origin = response_origin(values)
        self.centered = values - self.origin
        self.spread = float(np.ptp(self.centered))
