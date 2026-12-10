"""Linear interpolation between neighboring readings of a sampled trace."""

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from itertools import pairwise

import numpy as np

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
