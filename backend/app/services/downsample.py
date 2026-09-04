"""Reference oracle for retained-measurement SQL decimation.

This module is test-only and must not gain production callers.
"""

from __future__ import annotations

import math
import statistics
from typing import Optional, Sequence

__all__ = ["downsample_series"]

GAP_FACTOR = 4


def _is_finite(value: Optional[float]) -> bool:
    return value is not None and not (isinstance(value, float) and not math.isfinite(value))


def _is_usable_value(value: Optional[float]) -> bool:
    """Match the SQL selector's NULL and NaN exclusions."""
    return value is not None and not (isinstance(value, float) and math.isnan(value))


def downsample_series(
    times: Sequence[float],
    values: Sequence[Optional[float]],
    max_points: int,
) -> tuple[list[float], list[float], int]:
    """Reduce one series to bucket extrema, endpoints, and stored gap neighbors.

    Pairs with a non-finite time or missing/NaN value are dropped first;
    infinite values remain to match PostgreSQL extrema ordering. The interior
    uses ``(max_points - 2) // 2`` buckets because the pinned first and last
    samples count against the budget. Gap-neighbor protection may make the
    returned series exceed ``max_points``.

    Returns:
        ``(times, values, original_count)`` where ``original_count`` is the
        number of usable samples before decimation.

    Raises:
        ValueError: If ``max_points`` is below 2.
    """
    if max_points < 2:
        raise ValueError("max_points must be at least 2")

    usable = [
        (time, value)
        for time, value in zip(times, values)
        if _is_finite(time) and _is_usable_value(value)
    ]
    original_count = len(usable)

    if original_count <= max_points:
        return [time for time, _ in usable], [value for _, value in usable], original_count

    interior = usable[1:-1]
    bucket_count = (max_points - 2) // 2
    kept_indices: set[int] = {0, original_count - 1}

    for bucket in range(bucket_count):
        start = bucket * len(interior) // bucket_count
        end = (bucket + 1) * len(interior) // bucket_count
        if start >= end:
            continue
        window = range(start, end)
        # +1 shifts an interior index back onto the full-series index space.
        kept_indices.add(min(window, key=lambda index: interior[index][1]) + 1)
        kept_indices.add(max(window, key=lambda index: interior[index][1]) + 1)

    positive_intervals = [
        usable[index][0] - usable[index - 1][0]
        for index in range(1, original_count)
        if usable[index][0] - usable[index - 1][0] > 0
    ]
    if positive_intervals:
        median_interval = statistics.median(positive_intervals)
        for index in range(1, original_count):
            if usable[index][0] - usable[index - 1][0] > GAP_FACTOR * median_interval:
                kept_indices.update((index - 1, index))

    kept = [usable[index] for index in sorted(kept_indices)]
    return [time for time, _ in kept], [value for _, value in kept], original_count
