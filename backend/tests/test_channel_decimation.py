"""Property coverage for numpy decimation against the retained-measurement oracle."""

from __future__ import annotations

import math
import statistics

import numpy as np
import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from app.services.channel_decimation import decimate_series
from tests.downsample_reference import downsample_series, gap_after_flags


class _IndexedTime(float):
    """Time carrying its input position through the oracle."""

    index: int

    def __new__(cls, value: float, index: int):
        instance = super().__new__(cls, value)
        instance.index = index
        return instance


# Dyadic steps keep every interval and both median formulas exact, so the oracle's
# mean of the middle pair and PostgreSQL's interpolation agree to the bit here.
_STEPS = st.sampled_from([0.0, 0.0, 0.25, 0.5, 1.0, 1.0, 1.0, 1.0, 2.0, 7.0, 50.0])
_VALUES = st.one_of(
    st.integers(min_value=-3, max_value=3).map(float),
    st.floats(allow_nan=True, allow_infinity=True),
    st.sampled_from([math.nan, math.inf, -math.inf, 0.0, -0.0]),
)


@st.composite
def _series(draw: st.DrawFn) -> tuple[list[float], list[float]]:
    length = draw(st.integers(min_value=0, max_value=300))
    start = float(draw(st.integers(min_value=-1_000, max_value=1_000)))
    steps = draw(st.lists(_STEPS, min_size=length, max_size=length))
    times = [start + sum(steps[: index + 1]) for index in range(length)]
    shape = draw(st.sampled_from(("mixed", "constant", "plateaus")))
    if shape == "constant":
        values = [draw(st.floats(allow_nan=False))] * length
    elif shape == "plateaus":
        width = draw(st.integers(min_value=2, max_value=40))
        levels = draw(st.lists(st.integers(-2, 2), min_size=length, max_size=length))
        values = [float(levels[index // width]) for index in range(length)]
    else:
        values = draw(st.lists(_VALUES, min_size=length, max_size=length))
    return times, values


def _oracle(times: list[float], values: list[float], max_points: int):
    retained, _, original_count = downsample_series(
        [_IndexedTime(time, index) for index, time in enumerate(times)], values, max_points
    )
    plottable = [index for index, value in enumerate(values) if not math.isnan(value)]
    plottable_times = [times[index] for index in plottable]
    indices = [time.index for time in retained]
    positive = [
        later - earlier
        for earlier, later in zip(plottable_times, plottable_times[1:], strict=False)
        if later > earlier
    ]
    return (
        indices,
        original_count,
        gap_after_flags(plottable_times, [plottable.index(index) for index in indices]),
        statistics.median(positive) if positive else None,
    )


@given(series=_series(), max_points=st.integers(min_value=2, max_value=120))
@example(series=([0.0, 1.0, 2.0], [1.0, 2.0, 3.0]), max_points=10)
@example(series=([float(i) for i in range(10)], [float(i % 3) for i in range(10)]), max_points=10)
@example(series=([float(i) for i in range(11)], [1.0] * 11), max_points=10)
@example(series=([float(i) for i in range(40)], [math.inf, math.nan] * 20), max_points=11)
@settings(max_examples=500, deadline=None, derandomize=True)
def test_decimation_selects_the_oracle_points_for_generated_series(series, max_points):
    times, values = series
    indices, original_count, gap_after, median = _oracle(times, values, max_points)

    result = decimate_series(times, values, max_points)

    assert result.indices.tolist() == indices
    assert result.original_point_count == original_count
    assert result.gap_after.tolist() == gap_after
    assert result.median_interval_hours == median
    assert result.gap_reasons == tuple("cadence" if gap else None for gap in gap_after)
    assert result.terminal_gap_reason is None


@given(
    values=st.lists(st.floats(-1e6, 1e6), min_size=30, max_size=200),
    max_points=st.integers(min_value=2, max_value=29),
    data=st.data(),
)
@settings(max_examples=200, deadline=None, derandomize=True)
def test_unavailable_points_break_the_series_without_being_retained(values, max_points, data):
    unavailable = data.draw(
        st.lists(st.booleans(), min_size=len(values), max_size=len(values)).filter(
            lambda marks: not all(marks)
        )
    )
    times = [float(index) for index in range(len(values))]

    available = [index for index, mark in enumerate(unavailable) if not mark]

    result = decimate_series(times, values, max_points, unavailable=unavailable)
    without = decimate_series(
        [times[index] for index in available], [values[index] for index in available], max_points
    )

    kept = result.indices.tolist()
    assert kept == [available[rank] for rank in without.indices.tolist()]
    crossed = [
        any(unavailable[earlier:later]) for earlier, later in zip(kept, kept[1:], strict=False)
    ] + [False]
    assert [reason == "source_unavailable" for reason in result.gap_reasons] == crossed
    assert all(result.gap_after[index] for index, hit in enumerate(crossed) if hit)
    assert (result.terminal_gap_reason == "source_unavailable") is any(unavailable[kept[-1] :])


@pytest.mark.parametrize(
    ("times", "max_points", "reason"),
    [
        pytest.param([0.0, 1.0], 1, "max_points", id="budget-below-two"),
        pytest.param([1.0, 0.0], 10, "stored order", id="times-out-of-order"),
        pytest.param([0.0, math.inf], 10, "times.*finite", id="infinite-time"),
        pytest.param([0.0, math.nan], 10, "times.*finite", id="nan-time"),
    ],
)
def test_decimation_refuses_input_the_selector_cannot_hold(times, max_points, reason):
    with pytest.raises(ValueError, match=reason):
        decimate_series(times, [1.0, 2.0], max_points)


@pytest.mark.parametrize(
    ("values", "unavailable"),
    [
        pytest.param([1.0, 2.0, 3.0], None, id="values"),
        pytest.param([1.0, 2.0], [False], id="unavailable"),
    ],
)
def test_decimation_refuses_arrays_of_different_lengths(values, unavailable):
    with pytest.raises(ValueError, match="differ in length"):
        decimate_series([0.0, 1.0], values, 10, unavailable=unavailable)


def test_a_series_with_no_plottable_point_returns_nothing():
    result = decimate_series([0.0, 1.0], [np.nan, np.nan], 10, unavailable=[True, False])

    assert result.indices.size == 0
    assert result.original_point_count == 0
    assert result.median_interval_hours is None
    assert result.gap_after.size == 0
    assert result.gap_reasons == ()
    assert result.terminal_gap_reason is None
