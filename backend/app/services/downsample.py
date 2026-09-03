"""Reference oracle for retained-measurement SQL decimation.

This module is test-only and must not gain production callers.
"""

from __future__ import annotations

import math
from typing import Optional, Sequence

__all__ = ["downsample_series"]


def _is_finite(value: Optional[float]) -> bool:
    """Report whether a value is a usable finite number.

    Infinity has to be excluded, not just NaN: an infinite sample is always its
    bucket's minimum or maximum, so extrema-preserving decimation would retain it
    in preference to every real reading around it.
    """
    return value is not None and not (isinstance(value, float) and not math.isfinite(value))


def downsample_series(
    times: Sequence[float],
    values: Sequence[Optional[float]],
    max_points: int,
) -> tuple[list[float], list[float], int]:
    """Reduce one series to at most ``max_points`` real samples.

    Splits the series into equal-count buckets and keeps the minimum and the
    maximum of each bucket, so a single-sample spike or dip survives decimation.
    The first and last samples are always kept, output stays sorted ascending,
    and no value is ever interpolated or averaged.

    The first and last samples are pinned out of the point budget, so the
    interior is split into ``(max_points - 2) // 2`` buckets rather than
    ``max_points // 2``: budgeting the pinned pair is what keeps the output at
    or under ``max_points``. Global extrema therefore survive for any
    ``max_points`` of 4 or more; below that only the first and last samples fit.

    Args:
        times: Sample timestamps in ascending order. A pair whose time is
            missing or non-finite is dropped, because it has no place on the
            axis the decimation buckets by.
        values: Sample values, positionally paired with ``times``. ``None``,
            NaN, and infinite entries are dropped before bucketing rather than
            treated as extrema.
        max_points: Upper bound on returned points. Must be at least 2.

    Returns:
        Tuple of (times, values, original_count) where ``original_count`` is the
        number of usable samples before decimation.

    Raises:
        ValueError: If ``max_points`` is below 2.
    """
    if max_points < 2:
        raise ValueError("max_points must be at least 2")

    usable = [
        (time, value)
        for time, value in zip(times, values)
        if _is_finite(time) and _is_finite(value)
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
