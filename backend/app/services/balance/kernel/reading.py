"""The arithmetic a reactor balance reads its series with, none of which refuses.

The balance kernel checks brackets, segments, counters and ranges before it calls these,
and checks its callers' arguments with them.
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterable, Iterator, Sequence
from decimal import Decimal
from fractions import Fraction
from itertools import accumulate, pairwise

from app.services.balance.kernel.record import (
    Pairs,
    ReactorRecord,
    SampleOrder,
    Series,
    require_number,
)


def check_number(value: float, name: str) -> None:
    """Raise ``ValueError`` unless the value is a number other than NaN."""
    require_number(value, name)
    if math.isnan(value):
        raise ValueError(f"{name} must not be NaN")


def check_gap(max_bracket_gap_hours: float) -> None:
    """Raise ``ValueError`` unless the gap cap is a number at or above 0."""
    check_number(max_bracket_gap_hours, "max_bracket_gap_hours")
    if max_bracket_gap_hours < 0:
        raise ValueError("max_bracket_gap_hours must not be negative")


def check_call(start_hours: float, end_hours: float, max_bracket_gap_hours: float) -> None:
    """Raise ``ValueError`` unless the bounds and the gap are numbers in order."""
    check_number(start_hours, "start_hours")
    check_number(end_hours, "end_hours")
    check_gap(max_bracket_gap_hours)
    if start_hours > end_hours:
        raise ValueError("start_hours must not be after end_hours")


def linear(series: Series, time: float) -> float:
    """Return the reading at a time, or linear interpolation between the two around it."""
    times, values = series.times_hours, series.values
    right = bisect_left(times, time)
    if times[right] == time:
        return values[right]
    t_a, t_b, v_a, v_b = times[right - 1], times[right], values[right - 1], values[right]
    return v_a + (v_b - v_a) * (time - t_a) / (t_b - t_a)


def exact(value: float | Fraction) -> Fraction:
    """Return a number as the shortest decimal that it is stored for.

    The doubles stored for 1.25 and 0.8 do not multiply to 1, but the readings do.
    """
    return value if isinstance(value, Fraction) else Fraction(Decimal(repr(float(value))))


def exact_linear(
    times: Sequence[float], values: Sequence[float | Fraction], time: float
) -> Fraction:
    """Return the interpolation that ``linear`` rounds, as an exact ratio."""
    right = bisect_left(times, time)
    if times[right] == time:
        return exact(values[right])
    t_a, t_b, v_a, v_b = map(
        exact, (times[right - 1], times[right], values[right - 1], values[right])
    )
    return v_a + (v_b - v_a) * (exact(time) - t_a) / (t_b - t_a)


def used(series: Series, time: float) -> tuple[int, ...]:
    """Return the index of the reading at a time, or of the two readings around it."""
    right = bisect_left(series.times_hours, time)
    return (right,) if series.times_hours[right] == time else (right - 1, right)


def window_change(
    series: Series, start: float, end: float
) -> tuple[float, tuple[float, ...]] | None:
    """Return the interpolated change and the reading times used at both bounds."""
    times = series.times_hours
    if not times or not times[0] <= start <= end <= times[-1]:
        return None
    indices = sorted({*used(series, start), *used(series, end)})
    return linear(series, end) - linear(series, start), tuple(times[i] for i in indices)


def segments(series: Series, start: float, end: float) -> range:
    """Return the index of the later reading of each segment between two bracketed times.

    A time on a reading opens no segment, so a single time uses the segment around it when
    it falls between two readings and none when it falls on one.
    """
    times = series.times_hours
    return range(bisect_right(times, start), bisect_left(times, end) + 1)


def knots(start: float, end: float, *clocks: Sequence[float]) -> list[float]:
    """Return both times and every reading time of the clocks strictly between them."""
    inner = {
        time
        for clock in clocks
        for time in clock[bisect_right(clock, start) : bisect_left(clock, end)]
    }
    return [start, *sorted(inner), end]


def observations(times: Sequence[float], start: float, end: float) -> Sequence[float]:
    """Return observations within the inclusive bounds."""
    return times[bisect_left(times, start) : bisect_right(times, end)]


def assay_clocks(
    record: ReactorRecord, species: Sequence[str], start: float, end: float
) -> dict[str, Sequence[float]]:
    """Return the selected clock for each named species that requires assays."""
    assays = record.concentrations_g_per_l
    return {
        name: observations(assays[name].times_hours if name in assays else (), start, end)
        for name in species
        if name not in record.sorts
    }


def shared_times(clocks: Iterable[Sequence[float]]) -> list[float]:
    """Return the ordered times every clock has in common."""
    observed = [set(clock) for clock in clocks]
    return sorted(set.intersection(*observed)) if observed else []


def simpson_steps(
    times: Sequence[float], counter: Series, rate: Callable[[float], float]
) -> Iterator[float]:
    """Yield the integral of ``rate`` over a counter linear between each two consecutive times.

    It is exact where the rate is a quadratic between consecutive times.
    """
    counted = [linear(counter, time) for time in times]
    for (t_a, c_a), (t_b, c_b) in pairwise(zip(times, counted, strict=True)):
        yield (c_b - c_a) / 6 * (rate(t_a) + 4 * rate((t_a + t_b) / 2) + rate(t_b))


def simpson(times: Sequence[float], counter: Series, rate: Callable[[float], float]) -> float:
    """Return the integral of ``rate`` over a counter linear between consecutive times."""
    return math.fsum(simpson_steps(times, counter, rate))


def _mean_linear_ratio(start: tuple[float, float], end: tuple[float, float]) -> float:
    """Return the mean ratio of two linear functions with positive denominators."""
    if start[1] > end[1]:
        start, end = end, start
    numerator_a, denominator_a = start
    numerator_b, denominator_b = end
    ratio = denominator_a / denominator_b
    if ratio > 0.999:
        change = (denominator_b - denominator_a) / denominator_a
        # The Taylor expansion avoids cancellation in the weight as the change tends to zero.
        weight = 0.5 + change * (-1 / 6 + change * (1 / 12 + change * (-1 / 20 + change / 30)))
    else:
        delta = 1 - ratio
        # For widely separated masses delta can round to one.
        log_ratio = (
            -math.log1p(-delta)
            if ratio >= 0.5
            else math.log(denominator_b) - math.log(denominator_a)
        )
        weight = ratio * (log_ratio - delta) / (delta * delta)
    return weight * (numerator_a / denominator_a) + (1 - weight) * (numerator_b / denominator_b)


def dilution(
    times: Sequence[float],
    sampled: Series,
    clock: Sequence[float],
    inverse_volume_terms: Callable[[float], tuple[float, float]],
) -> list[float]:
    """Return the integral of a sampled-volume counter over the working volume to each time.

    Between the merged knots, the counter and both terms of the inverse volume ratio are
    linear. Each piece is the sampled change times the mean of that ratio.
    """
    total, cumulative = 0.0, [0.0]
    for start, end in pairwise(times):
        points = knots(start, end, sampled.times_hours, clock)
        inverse_volumes = [inverse_volume_terms(time) for time in points]
        counted = [linear(sampled, time) for time in points]
        for (v_a, s_a), (v_b, s_b) in pairwise(zip(inverse_volumes, counted, strict=True)):
            total += (s_b - s_a) * _mean_linear_ratio(v_a, v_b)
        cumulative.append(total)
    return cumulative


def trapezoid(series: Series) -> list[float]:
    """Return the running trapezoid sum of a series at each of its times, 0 at the first."""
    steps = (
        trapezoid_step(t_b - t_a, v_a, v_b)
        for (t_a, v_a), (t_b, v_b) in pairwise(zip(series.times_hours, series.values, strict=True))
    )
    return list(accumulate(steps, initial=0.0)) if series.times_hours else []


def trapezoid_step(width: float, start_rate: float, end_rate: float) -> float:
    """Return the area of one trapezoid."""
    return (start_rate + end_rate) / 2 * width


def event_in_window(time: float, start: float, end: float, order: SampleOrder) -> bool:
    """Return whether the readings bound the event in the declared sample order."""
    if order is SampleOrder.AFTER:
        return start < time <= end
    return start <= time < end


def event_pairs(
    pairs: Pairs, start: float, end: float, order: SampleOrder
) -> list[tuple[float, float]]:
    """Return listed events in the interval bounded by readings in the given order."""
    return [(time, amount) for time, amount in pairs if event_in_window(time, start, end, order)]
