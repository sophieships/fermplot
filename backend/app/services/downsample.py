"""Reference oracle for retained-measurement SQL decimation.

This module is test-only and must not gain production callers.
"""

from __future__ import annotations

import math
import statistics
from typing import Optional, Sequence

__all__ = ["downsample_series", "gap_after_flags"]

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
    """Reduce one series to at most ``max_points`` samples: bucket extrema plus first and last.

    Pairs with a non-finite time or missing/NaN value are dropped first;
    infinite values remain to match PostgreSQL extrema ordering. The interior
    uses ``(max_points - 2) // 2`` buckets because the pinned first and last
    samples count against the budget.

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

    kept = [usable[index] for index in sorted(kept_indices)]
    return [time for time, _ in kept], [value for _, value in kept], original_count


def gap_after_flags(
    times: Sequence[float],
    retained_indices: Sequence[int],
) -> list[bool]:
    """Flag the retained points that a stored gap follows, mirroring the SQL rule.

    A gap is a stored interval wider than ``GAP_FACTOR`` times the median positive
    interval of the whole series. The flag sits on the retained point that precedes
    it, which is why it is computed after decimation: the two stored points either
    side of the gap need not survive for the client to break the line there.
    """
    positive = [
        times[index] - times[index - 1]
        for index in range(1, len(times))
        if times[index] - times[index - 1] > 0
    ]
    if not positive:
        return [False] * len(retained_indices)
    threshold = GAP_FACTOR * statistics.median(positive)
    return [
        any(
            times[index] - times[index - 1] > threshold
            for index in range(start + 1, end + 1)
        )
        for start, end in zip(retained_indices, retained_indices[1:], strict=False)
    ] + ([False] if retained_indices else [])
