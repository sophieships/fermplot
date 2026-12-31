"""Full-resolution summary values for series readings."""

import math

import numpy as np
from numpy.typing import NDArray

from app.core.quality import DEFAULT_QUALITY_FILTER
from app.models.domain import CHANNEL_QUALITY_CODES
from app.schemas.series import SeriesSummary
from app.services.channel_points import ChannelPoints

_SUMMARY_QUALITY_CODES = [CHANNEL_QUALITY_CODES.index(name) for name in DEFAULT_QUALITY_FILTER]


def summary_usable_points(points: ChannelPoints) -> NDArray[np.bool_]:
    """Mark plottable readings of good or suspect quality."""
    return points.plottable & np.isin(points.quality, _SUMMARY_QUALITY_CODES)


def summarize_channel_points(points: ChannelPoints) -> SeriesSummary | None:
    """Aggregate the selected readings before the chart's point reduction."""
    usable = summary_usable_points(points)
    return summarize_readings(points.time_hours[usable], points.value[usable])


def summarize_readings(
    times: NDArray[np.float64], values: NDArray[np.float64]
) -> SeriesSummary | None:
    """Summarize the eligible readings and count ties at the latest time."""
    if not values.size:
        return None
    final = times == times.max()
    tie_count = int(final.sum())
    return SeriesSummary(
        last=float(values[final][0]) if tie_count == 1 else None,
        min=float(values.min()),
        max=float(values.max()),
        mean=math.fsum(values.tolist()) / values.size,
        last_tie_count=tie_count,
        first_hours=float(times.min()),
        last_hours=float(times.max()),
        min_hours=float(times[values == values.min()].min()),
        max_hours=float(times[values == values.max()].min()),
    )
