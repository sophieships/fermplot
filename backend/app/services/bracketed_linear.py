"""Linear interpolation between neighboring readings of a sampled trace."""

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from itertools import pairwise

import numpy as np
from numpy.typing import NDArray

from app.services.channel_decimation import GAP_FACTOR, median_positive_interval


@dataclass(frozen=True)
class BracketedLinear:
    """Read only exact or bracketed values within a sampled trace."""

    times: list[float]
    values: list[float | None]
    breaks: frozenset[float]
    median: float | None

    @classmethod
    def build(
        cls, times: list[float], values: list[float | None], *, capped: bool = True
    ) -> "BracketedLinear":
        """Build a sorted trace with optional cadence-based breaks."""
        if any(left == right for left, right in pairwise(times)):
            readings: dict[float, float | None] = {}
            for time, value in zip(times, values, strict=True):
                if readings.setdefault(time, value) != value:
                    readings[time] = None
            times, values = list(readings), list(readings.values())
        median = median_positive_interval(np.asarray(times))
        breaks = frozenset(
            right
            for left, right in pairwise(times)
            if capped and median is not None and right - left > GAP_FACTOR * median
        )
        return cls(times, values, breaks, median)

    def at(self, time: float) -> float | None:
        """Return the value at one time, skipping breaks and extrapolation."""
        right = bisect_left(self.times, time)
        if right < len(self.times) and self.times[right] == time:
            return self.values[right]
        if right == 0 or right == len(self.times) or self.times[right] in self.breaks:
            return None
        start, end = self.values[right - 1], self.values[right]
        if start is None or end is None:
            return None
        left_time, right_time = self.times[right - 1], self.times[right]
        return start + (end - start) * ((time - left_time) / (right_time - left_time))

    def interval(self, start: float, end: float) -> tuple[float, float] | None:
        """Return the end value and slope only across an uninterrupted interval."""
        start_value, end_value = self.at(start), self.at(end)
        if start_value is None or end_value is None:
            return None
        left, right = bisect_right(self.times, start), bisect_right(self.times, end)
        if any(self.values[i] is None or self.times[i] in self.breaks for i in range(left, right)):
            return None
        return end_value, (end_value - start_value) / (end - start)


@dataclass(frozen=True, eq=False)
class BracketedArray:
    """Evaluate a sorted trace at a grid without materializing individual readings."""

    times: NDArray[np.float64]
    values: NDArray[np.float64]
    median: float | None
    capped: bool

    @classmethod
    def build(
        cls, times: NDArray[np.float64], values: NDArray[np.float64], *, capped: bool
    ) -> "BracketedArray":
        """Keep identical duplicate values and mark conflicting observations unavailable."""
        if (times[1:] < times[:-1]).any():
            order = times.argsort(kind="stable")
            times, values = times[order], values[order]
        distinct = times[1:] != times[:-1]
        if not distinct.all():
            starts = np.flatnonzero(np.r_[True, distinct])
            agree = np.minimum.reduceat(values, starts) == np.maximum.reduceat(values, starts)
            times, values = times[starts], np.where(agree, values[starts], np.nan)
        return cls(times, values, median_positive_interval(times), capped)

    def at(
        self,
        grid: NDArray[np.float64],
        *,
        hold: bool = False,
        bracket_scale: NDArray[np.float64] | None = None,
    ) -> NDArray[np.float64]:
        """Accumulate endpoint magnitudes in bracket_scale only where interpolating."""
        if not self.times.size:
            return np.full_like(grid, np.nan)
        right = np.minimum(self.times.searchsorted(grid), len(self.times) - 1)
        left = np.maximum(right - 1, 0)
        start, end = self.times[left], self.times[right]
        span = end - start
        lower, upper = self.values[left], self.values[right]
        exact = grid == end
        result = np.where(exact, upper, np.nan)
        bracketed = (start < grid) & (grid < end) & ~np.isnan(lower) & ~np.isnan(upper)
        if self.capped and self.median is not None:
            bracketed &= span <= GAP_FACTOR * self.median
        if hold:
            result[bracketed] = lower[bracketed]
            return result
        if bracket_scale is not None:
            for endpoint in (lower, upper):
                np.maximum(bracket_scale, np.abs(endpoint), out=bracket_scale, where=bracketed)
        delta = (grid[bracketed] - start[bracketed]) / span[bracketed]
        result[bracketed] = lower[bracketed] + (upper[bracketed] - lower[bracketed]) * delta
        return result
