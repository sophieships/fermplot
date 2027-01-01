"""Full-resolution summary values for series readings."""

import math

import numpy as np
from numpy.typing import NDArray

from app.core.quality import DEFAULT_QUALITY_FILTER
from app.models.domain import CHANNEL_QUALITY_CODES
from app.schemas.series import SeriesSummary
from app.services.channel_points import ChannelPoints

_SUMMARY_QUALITY_CODES = [CHANNEL_QUALITY_CODES.index(name) for name in DEFAULT_QUALITY_FILTER]


def summary_candidates(points: ChannelPoints) -> NDArray[np.bool_]:
    """Treatment lines keep filtered numbers as breaks. Only a source NaN can block an endpoint."""
    return np.isin(points.quality, _SUMMARY_QUALITY_CODES) & (
        ~points.unavailable | np.isnan(points.value)
    )


def summarize_channel_points(points: ChannelPoints) -> SeriesSummary | None:
    """Aggregate the selected readings before the chart's point reduction."""
    candidates = summary_candidates(points)
    usable = candidates & points.plottable
    unread = candidates & points.unavailable
    return summarize_readings(
        points.time_hours[usable],
        points.value[usable],
        last_unread=float(points.time_hours[unread].max(initial=-np.inf)),
    )


def summarize_readings(
    times: NDArray[np.float64], values: NDArray[np.float64], *, last_unread: float = -math.inf
) -> SeriesSummary | None:
    """Summarize the eligible readings and count ties at the latest time."""
    if not values.size:
        return None
    latest = times.max()
    final = times == latest
    tie_count = int(final.sum())
    return SeriesSummary(
        last=float(values[final][0]) if tie_count == 1 and latest >= last_unread else None,
        min=float(values.min()),
        max=float(values.max()),
        mean=math.fsum(values.tolist()) / values.size,
        last_tie_count=tie_count if latest >= last_unread else 1,
        first_hours=float(times.min()),
        last_hours=float(times.max()),
        min_hours=float(times[values == values.min()].min()),
        max_hours=float(times[values == values.max()].min()),
    )
