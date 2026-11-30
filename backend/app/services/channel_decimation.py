"""Decimate one stored series held in numpy arrays to the points a plot needs."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import ArrayLike, NDArray

from app.schemas.series import SeriesGapReason, TerminalGapReason

GAP_FACTOR = 4
CADENCE_GAP: SeriesGapReason = "cadence"
SOURCE_UNAVAILABLE_GAP: TerminalGapReason = "source_unavailable"


@dataclass(frozen=True)
class DecimatedSeries:
    """The retained points of one series and the facts of its complete stored form.

    Attributes:
        indices: Positions of the retained points in the arrays that were passed in.
        original_point_count: Plottable points before decimation.
        median_interval_hours: Median positive interval between plottable points.
        gap_after: Whether a break separates each retained point from the next one.
        gap_reasons: Why each break exists, None where there is none.
        terminal_gap_reason: Why the series breaks after its last retained point.
    """

    indices: NDArray[np.intp]
    original_point_count: int
    median_interval_hours: float | None
    gap_after: NDArray[np.bool_]
    gap_reasons: tuple[SeriesGapReason | None, ...]
    terminal_gap_reason: TerminalGapReason | None


def _first_per_bucket(matches: NDArray[np.bool_], bucket_of: NDArray[np.intp]) -> NDArray[np.intp]:
    hits = np.flatnonzero(matches)
    owners = bucket_of[hits]
    return hits[np.concatenate(([True], owners[1:] != owners[:-1]))]


def retained_ranks(values: NDArray[np.float64], max_points: int) -> NDArray[np.intp]:
    """Return the ranks kept from a plottable series: both ends and every bucket's extrema.

    Args:
        values: Plottable values in stored order, none of them NaN.
        max_points: Point budget of the series.

    Raises:
        ValueError: If `max_points` is below 2.
    """
    if max_points < 2:
        raise ValueError("max_points must be at least 2")
    count = values.size
    if count <= max_points:
        return np.arange(count, dtype=np.intp)
    ends = np.array([0, count - 1], dtype=np.intp)
    bucket_count = (max_points - 2) // 2
    if not bucket_count:
        return ends
    interior = values[1:-1]
    starts = np.arange(bucket_count, dtype=np.int64) * interior.size // bucket_count
    bucket_of = np.repeat(
        np.arange(bucket_count, dtype=np.intp), np.diff(starts, append=interior.size)
    )
    lowest = _first_per_bucket(
        interior == np.minimum.reduceat(interior, starts)[bucket_of], bucket_of
    )
    highest = _first_per_bucket(
        interior == np.maximum.reduceat(interior, starts)[bucket_of], bucket_of
    )
    return np.unique(np.concatenate((ends, lowest + 1, highest + 1)))


def median_positive_interval(times: NDArray[np.float64]) -> float | None:
    """Return the median strictly positive interval of a series in stored order, if any."""
    intervals = np.diff(times)
    positive = intervals[intervals > 0]
    if not positive.size:
        return None
    lower_rank = (positive.size - 1) // 2
    upper_rank = positive.size // 2
    ordered = np.partition(positive, (lower_rank, upper_rank))
    lower = ordered[lower_rank]
    # Not the mean of the two: PostgreSQL's percentile_cont interpolates this way and the
    # mean can differ in the last bit, which moves an interval across the gap threshold.
    return float(lower + 0.5 * (ordered[upper_rank] - lower))


def decimate_series(
    times: ArrayLike,
    values: ArrayLike,
    max_points: int,
    *,
    unavailable: ArrayLike | None = None,
) -> DecimatedSeries:
    """Select the points of one filtered series to publish, with its cadence and breaks.

    A point is plottable when its value is not NaN and it is not marked unavailable;
    infinite values are plottable and compete as extrema. Cadence, breaks and counts
    are read from the complete series, so decimation cannot hide a break.

    Args:
        times: Elapsed hours of every point, in stored order.
        values: Value of every point, NaN where there is no reading.
        max_points: Point budget of the series.
        unavailable: Which points the source reported without a usable value.

    Raises:
        ValueError: If `max_points` is below 2, the arrays differ in length, or a time
            is not finite or precedes the one before it.
    """
    time_array = np.asarray(times, dtype=np.float64)
    value_array = np.asarray(values, dtype=np.float64)
    unavailable_mask = None if unavailable is None else np.asarray(unavailable, dtype=np.bool_)
    lengths = [
        array.size for array in (time_array, value_array, unavailable_mask) if array is not None
    ]
    if len(set(lengths)) > 1:
        raise ValueError(f"times, values and unavailable differ in length: {lengths}")
    if not np.isfinite(time_array).all() or (np.diff(time_array) < 0).any():
        raise ValueError("times must be finite and in stored order")

    plottable = ~np.isnan(value_array)
    if unavailable_mask is None:
        unavailable_total = 0
        unavailable_before = np.zeros(int(plottable.sum()), dtype=np.int64)
    else:
        plottable &= ~unavailable_mask
        unavailable_total = int(unavailable_mask.sum())
        unavailable_before = np.cumsum(unavailable_mask)[plottable]

    stored = np.flatnonzero(plottable)
    kept = retained_ranks(value_array[stored], max_points)
    plottable_times = time_array[stored]
    median = median_positive_interval(plottable_times)
    gaps_before = np.zeros(stored.size, dtype=np.int64)
    if median is not None:
        gaps_before[1:] = np.cumsum(np.diff(plottable_times) > GAP_FACTOR * median)

    cadence_break = np.zeros(kept.size, dtype=np.bool_)
    unavailable_break = np.zeros(kept.size, dtype=np.bool_)
    cadence_break[:-1] = np.diff(gaps_before[kept]) > 0
    unavailable_break[:-1] = np.diff(unavailable_before[kept]) > 0
    reasons = np.full(kept.size, None, dtype=object)
    reasons[cadence_break] = CADENCE_GAP
    reasons[unavailable_break] = SOURCE_UNAVAILABLE_GAP
    return DecimatedSeries(
        indices=stored[kept],
        original_point_count=int(stored.size),
        median_interval_hours=median,
        gap_after=cadence_break | unavailable_break,
        gap_reasons=tuple(reasons.tolist()),
        terminal_gap_reason=(
            SOURCE_UNAVAILABLE_GAP
            if kept.size and unavailable_total > unavailable_before[kept[-1]]
            else None
        ),
    )
