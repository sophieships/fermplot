"""The search that chooses a run's exponential growth window."""

import math
from dataclasses import dataclass

import numpy as np

LN_2 = math.log(2)
MIN_WINDOW_POINTS = 5
MIN_WINDOW_R_SQUARED = 0.95
SLOPE_TIE_TOLERANCE = 1e-9
WINDOW_CHECK_BUDGET = 1 << 25
_BLOCK_CELLS = 1 << 18
_SUB_BLOCKS = 8
_SUB_BLOCK_ENDS = 32


@dataclass(frozen=True, slots=True)
class GrowthWindow:
    """Closed native-hour bounds of the chosen exponential window, or none.

    ``nonpositive_excluded`` counts the finite observations the search skipped because
    a logarithm needs a positive value. ``budget_exceeded`` says the search stopped,
    without bounds, because it needed more than ``WINDOW_CHECK_BUDGET`` window checks.
    """

    start_hours: float | None
    end_hours: float | None
    nonpositive_excluded: int
    budget_exceeded: bool = False
    starts_at_first_reading: bool = False


@dataclass(frozen=True, slots=True)
class _Prefix:
    """Sums of the regression terms over the points before each distinct time, and the times.

    Windows are given by indexes into ``time``: the window ``start`` to ``end`` holds every
    point at those times and between them.
    """

    count: np.ndarray
    t: np.ndarray
    y: np.ndarray
    tt: np.ndarray
    ty: np.ndarray
    yy: np.ndarray
    time: np.ndarray

    def moments(
        self, start: np.ndarray, end: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Centred sums of squares and products of time and log value over each window."""
        after = end + 1
        m = self.count[after] - self.count[start]
        sum_t = self.t[after] - self.t[start]
        sum_y = self.y[after] - self.y[start]
        sxx = self.tt[after] - self.tt[start] - sum_t * sum_t / m
        sxy = self.ty[after] - self.ty[start] - sum_t * sum_y / m
        syy = self.yy[after] - self.yy[start] - sum_y * sum_y / m
        return sxx, sxy, syy

    def doubles(self, start: np.ndarray, end: np.ndarray) -> np.ndarray:
        """Whether the fitted change over each window reaches ln 2."""
        after = end + 1
        m = self.count[after] - self.count[start]
        sum_t = self.t[after] - self.t[start]
        sxx = m * (self.tt[after] - self.tt[start]) - sum_t * sum_t
        sxy = m * (self.ty[after] - self.ty[start]) - sum_t * (self.y[after] - self.y[start])
        return (sxx > 0) & (sxy * (self.time[end] - self.time[start]) >= LN_2 * sxx)

    def may_double(self, start: np.ndarray, first: np.ndarray, last: np.ndarray) -> np.ndarray:
        """Whether a window from ``start`` ending between ``first`` and ``last`` may double."""
        # |slope| <= sqrt(syy / sxx) by Cauchy-Schwarz, and adding points never shrinks sxx
        # or syy, so this bound covers every end in the range; the 1% margin is for rounding.
        sxx, _, _ = self.moments(start, first)
        _, _, syy = self.moments(start, last)
        span = self.time[last] - self.time[start]
        return ~((sxx > 0) & (span * span * syy < 0.98 * LN_2**2 * sxx))


def doubling_time(rate: float | None) -> float | None:
    """Return the fitted doubling time in hours for a positive log-linear rate."""
    return LN_2 / rate if rate is not None and rate > 0 else None


def growth_window(time: list[float], biomass: list[float]) -> GrowthWindow:
    """Choose the steepest log-linear window in which the fitted biomass doubles.

    Points at the same time enter or leave a window together. A candidate is, for
    each start time, the shortest run of consecutive times holding at least ``min(5, n)``
    finite positive points whose fitted slope times its span reaches ln 2. It
    qualifies with a positive slope and R² of at least 0.95. The steepest qualifying
    candidate wins and, among slopes within a relative 1e-9 of it, the earliest. The
    fit only ranks candidates; callers compute the reported rate over the returned
    bounds.
    """
    finite = [
        (float(t), float(x))
        for t, x in zip(time, biomass, strict=True)
        if t is not None and x is not None and math.isfinite(t) and math.isfinite(x)
    ]
    # Sorting on the value too fixes the summation order within a time, so the
    # rounding of the prefix sums cannot depend on row order.
    points = sorted(pair for pair in finite if pair[1] > 0)
    nonpositive = len(finite) - len(points)
    n = len(points)
    if n < 3:
        return GrowthWindow(None, None, nonpositive)

    times = np.array([pair[0] for pair in points])
    distinct, first_point = np.unique(times, return_index=True)
    before = np.append(first_point, n)
    # Times are offset to the first point so the prefix sums of t and t² keep their
    # low digits on long runs.
    t = times - times[0]
    y = np.log(np.array([pair[1] for pair in points]))
    sums = (
        np.concatenate(([0.0], np.cumsum(terms)))[before] for terms in (t, y, t * t, t * y, y * y)
    )
    prefix = _Prefix(before, *sums, time=distinct - distinct[0])

    candidates = _shortest_doubling_windows(prefix, min(MIN_WINDOW_POINTS, n))
    if candidates is None:
        return GrowthWindow(None, None, nonpositive, budget_exceeded=True)
    starts, ends = candidates
    sxx, sxy, syy = prefix.moments(starts, ends)
    with np.errstate(divide="ignore", invalid="ignore"):
        qualifies = (sxx > 0) & (syy > 0) & (sxy * sxy / (sxx * syy) >= MIN_WINDOW_R_SQUARED)
    if not qualifies.any():
        return GrowthWindow(None, None, nonpositive)
    starts, ends = starts[qualifies], ends[qualifies]
    slopes = sxy[qualifies] / sxx[qualifies]
    chosen = np.flatnonzero(slopes >= slopes.max() * (1 - SLOPE_TIE_TOLERANCE))[0]
    start_hours = float(distinct[starts[chosen]])
    return GrowthWindow(
        start_hours,
        float(distinct[ends[chosen]]),
        nonpositive,
        starts_at_first_reading=start_hours <= points[0][0],
    )


def _shortest_doubling_windows(
    prefix: _Prefix, min_points: int
) -> tuple[np.ndarray, np.ndarray] | None:
    """Each start that has a doubling window, in order, and the end of its shortest one.

    Every start tries its ends afresh, outward from its shortest window of ``min_points``
    points, in blocks half as wide as their distance from it. ``may_double`` skips a block,
    then each sub-block, that cannot double; a start leaves once an end doubles or none is
    left. Each window whose sums are read is one check, so a bound is two; the search
    returns None before it would make more than ``WINDOW_CHECK_BUDGET`` checks.
    """
    times = len(prefix.time)
    shortest = np.searchsorted(prefix.count, prefix.count[:-1] + min_points) - 1
    found = np.full(times, -1)
    active = np.flatnonzero(shortest < times)
    offset = 0
    left = WINDOW_CHECK_BUDGET
    while active.size:
        width = max(1, offset // 2)
        first = shortest[active] + offset
        last = np.minimum(first + width - 1, times - 1)
        if (left := left - 2 * active.size) < 0:
            return None
        open_block = prefix.may_double(active, first, last)
        rows, row_first, row_last = active[open_block], first[open_block], last[open_block]
        step = min(width, max(_SUB_BLOCK_ENDS, -(-width // _SUB_BLOCKS)))
        for low in range(0, width, step):
            sub_first = row_first + low
            sub_last = np.minimum(sub_first + step - 1, row_last)
            pick = np.flatnonzero((found[rows] < 0) & (sub_first <= sub_last))
            if (left := left - 2 * pick.size) < 0:
                return None
            pick = pick[prefix.may_double(rows[pick], sub_first[pick], sub_last[pick])]
            if (left := left - step * pick.size) < 0:
                return None
            found[rows[pick]] = _first_doubling_end(prefix, rows[pick], sub_first[pick], step)
        active = active[(found[active] < 0) & (last < times - 1)]
        offset += width
    starts = np.flatnonzero(found >= 0)
    return starts, found[starts]


def _first_doubling_end(
    prefix: _Prefix, start: np.ndarray, first: np.ndarray, width: int
) -> np.ndarray:
    """The first of ``width`` ends from ``first`` whose window doubles, or -1."""
    times = len(prefix.time)
    result = np.full(start.size, -1)
    rows_per_chunk = max(1, _BLOCK_CELLS // width)
    for low in range(0, start.size, rows_per_chunk):
        chunk = slice(low, low + rows_per_chunk)
        end = first[chunk, None] + np.arange(width)
        doubled = (end < times) & prefix.doubles(start[chunk, None], np.minimum(end, times - 1))
        hit = doubled.any(axis=1)
        result[chunk][hit] = end[hit, doubled[hit].argmax(axis=1)]
    return result
