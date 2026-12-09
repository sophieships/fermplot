"""Property coverage for the cumulative sampling correction of a reactor's working volume.

Set ``FERMPLOT_PROPERTY_MAX_EXAMPLES`` for an extended, randomized search.

A draw that removes a share ``s`` of the broth leaves every concentration unchanged and
scales every amount by ``1 - s``, so the correction it adds is ``-ln(1 - s)``. The
oracles below follow from that alone: draws add, simultaneous draws are one draw of
their sum, and a run recorded with readings before or after its samples is one run.
"""

from __future__ import annotations

import math
import os

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.services.balance.kernel import (
    MeasuredVolume,
    ReactorRecord,
    SampleOrder,
    Series,
    VolumeReading,
    corrected_log_amounts,
)

_GAP_HOURS = 1e6
_EXTENDED = os.environ.get("FERMPLOT_PROPERTY_MAX_EXAMPLES")
_settings = settings(
    max_examples=int(_EXTENDED or "300"), deadline=None, derandomize=_EXTENDED is None
)

_volumes = st.floats(min_value=0.05, max_value=20_000.0)
_shares = st.floats(min_value=1e-4, max_value=0.5)
_feeds = st.floats(min_value=0.0, max_value=0.5)


def _correction(
    volume_points, readings, *, order=SampleOrder.BEFORE, withdrawals=(), harvested=(), sampled=None
):
    at = dict(volume_points)
    # One gram at each reading makes its uncorrected log amount zero.
    record = ReactorRecord(
        MeasuredVolume(Series.from_points(volume_points), VolumeReading.UNGASSED_VOLUME),
        {"tracer": Series(readings, [1 / at[time] for time in readings])},
        sampled_volume_l=sampled,
        withdrawals=None if sampled is not None else tuple(withdrawals),
        harvested=tuple(harvested),
        sample_order=order,
    )
    result = corrected_log_amounts(
        record, "tracer", readings[0], readings[-1], max_bracket_gap_hours=_GAP_HOURS
    )
    assert isinstance(result, Series), result
    assert result.times_hours == tuple(readings)
    return result.values


@st.composite
def _runs(draw: st.DrawFn):
    """A run with draws at sample times, each taken from the broth present just before it."""
    count = draw(st.integers(min_value=1, max_value=8))
    gaps = draw(st.lists(st.floats(0.25, 24.0), min_size=count + 1, max_size=count + 1))
    times = [math.fsum(gaps[: i + 1]) for i in range(count + 1)]
    draw_times, end = times[:-1], times[-1]
    start = volume = draw(_volumes)
    shares = draw(st.lists(_shares, min_size=count, max_size=count))
    feeds = draw(st.lists(_feeds, min_size=count, max_size=count))
    before, draws = [], []
    for share, feed in zip(shares, feeds, strict=True):
        volume *= 1 + feed
        before.append(volume)
        draws.append(share * volume)
        volume -= share * volume
    return start, draw_times, before, draws, end, volume


def _expected(shares):
    return math.fsum(-math.log1p(-share) for share in shares)


@given(
    volume=_volumes,
    share=_shares,
    count=st.integers(min_value=1, max_value=12),
    order=st.sampled_from(SampleOrder),
)
@_settings
def test_n_equal_shares_correct_by_n_times_minus_log_of_the_remainder(volume, share, count, order):
    draw_times = [float(i + 1) for i in range(count)]
    end = count + 1.0
    points = [(0.0, volume)]
    current = volume
    for time in draw_times:
        taken = share * current
        points.append((time, current if order is SampleOrder.BEFORE else current - taken))
        current -= taken
    points.append((end, current))
    withdrawals = [(time, share * volume * (1 - share) ** i) for i, time in enumerate(draw_times)]
    correction = _correction(points, [0.0, *draw_times, end], order=order, withdrawals=withdrawals)

    assert correction[-1] == pytest.approx(-count * math.log1p(-share), rel=1e-12)


@given(run=_runs())
@_settings
def test_readings_before_or_after_the_samples_describe_one_run(run):
    start_volume, draw_times, before, draws, end, end_volume = run
    shares = [taken / volume for taken, volume in zip(draws, before, strict=True)]
    withdrawals = list(zip(draw_times, draws, strict=True))
    readings = [0.0, *draw_times, end]
    reading_before = _correction(
        [(0.0, start_volume), *zip(draw_times, before, strict=True), (end, end_volume)],
        readings,
        order=SampleOrder.BEFORE,
        withdrawals=withdrawals,
    )
    reading_after = _correction(
        [
            (0.0, start_volume),
            *(
                (time, volume - taken)
                for time, volume, taken in zip(draw_times, before, draws, strict=True)
            ),
            (end, end_volume),
        ],
        readings,
        order=SampleOrder.AFTER,
        withdrawals=withdrawals,
    )

    count = len(draw_times)
    assert reading_before == pytest.approx(
        [0.0, *(_expected(shares[:k]) for k in range(count)), _expected(shares)], rel=1e-12
    )
    assert reading_after == pytest.approx(
        [0.0, *(_expected(shares[: k + 1]) for k in range(count)), _expected(shares)], rel=1e-12
    )


@given(run=_runs(), data=st.data(), order=st.sampled_from(SampleOrder))
@_settings
def test_simultaneous_draws_correct_like_one_draw_of_their_sum(run, data, order):
    start_volume, draw_times, before, draws, end, end_volume = run
    reading = [
        volume if order is SampleOrder.BEFORE else volume - taken
        for volume, taken in zip(before, draws, strict=True)
    ]
    points = [(0.0, start_volume), *zip(draw_times, reading, strict=True), (end, end_volume)]
    readings = [0.0, *draw_times, end]
    whole = _correction(
        points, readings, order=order, withdrawals=list(zip(draw_times, draws, strict=True))
    )
    samples, harvests = [], []
    for time, taken in zip(draw_times, draws, strict=True):
        part = data.draw(st.floats(0.0, 1.0)) * taken
        samples.append((time, part))
        (harvests if data.draw(st.booleans()) else samples).append((time, taken - part))
    split = _correction(points, readings, order=order, withdrawals=samples, harvested=harvests)

    assert split == pytest.approx(whole, rel=1e-12)


@given(
    volume=_volumes,
    steps=st.lists(st.tuples(st.floats(0.1, 12.0), st.floats(0.0, 0.2)), min_size=2, max_size=10),
    data=st.data(),
)
@_settings
def test_a_sampled_volume_counter_that_drains_the_vessel_corrects_by_the_volume_ratio(
    volume, steps, data
):
    times, removed, volumes = [0.0], [0.0], [volume]
    for width, share in steps:
        times.append(times[-1] + width)
        taken = share * volumes[-1]
        removed.append(removed[-1] + taken)
        volumes.append(volumes[-1] - taken)
    internal = data.draw(st.lists(st.sampled_from(times[1:-1]), min_size=1, unique=True))
    readings = [0.0, *sorted(internal), times[-1]]
    at = dict(zip(times, volumes, strict=True))
    correction = _correction(list(at.items()), readings, sampled=Series(times, removed))

    assert correction == pytest.approx(
        [math.log(volume / at[time]) for time in readings], rel=1e-9, abs=1e-12
    )
