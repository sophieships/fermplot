"""Unit tests for the extrema-preserving series downsampler."""

import math

import pytest

from app.services.downsample import downsample_series


def test_under_cap_series_is_returned_unchanged():
    """A series at or below the cap keeps every sample and reports its size."""
    times = [0.0, 1.0, 2.0, 3.0]
    values = [10.0, 11.0, 12.0, 13.0]

    kept_times, kept_values, original_count = downsample_series(times, values, 100)

    assert kept_times == times
    assert kept_values == values
    assert original_count == 4


def test_exactly_at_cap_is_returned_unchanged():
    """The cap is inclusive: `len == max_points` is not decimated."""
    times = [float(i) for i in range(50)]
    values = [float(i) for i in range(50)]

    kept_times, kept_values, original_count = downsample_series(times, values, 50)

    assert kept_times == times
    assert kept_values == values
    assert original_count == 50


def test_global_extrema_survive_decimation():
    """The global minimum and maximum are never dropped."""
    times = [float(i) for i in range(1000)]
    values = [math.sin(i / 10) for i in range(1000)]
    values[371] = -99.0
    values[822] = 99.0

    kept_times, kept_values, original_count = downsample_series(times, values, 100)

    assert original_count == 1000
    assert -99.0 in kept_values
    assert 99.0 in kept_values
    assert kept_times[kept_values.index(-99.0)] == 371.0
    assert kept_times[kept_values.index(99.0)] == 822.0


def test_first_and_last_samples_survive():
    """Series endpoints are pinned so the chart still spans the full run."""
    times = [float(i) for i in range(5000)]
    values = [float(i % 7) for i in range(5000)]

    kept_times, kept_values, _ = downsample_series(times, values, 64)

    assert kept_times[0] == 0.0
    assert kept_values[0] == values[0]
    assert kept_times[-1] == 4999.0
    assert kept_values[-1] == values[-1]


def test_single_sample_spike_between_flat_regions_survives():
    """A one-sample excursion — the DO crash case — is not decimated away."""
    values = [5.0] * 10_000
    values[6421] = 0.1
    times = [i * 0.01 for i in range(10_000)]

    kept_times, kept_values, _ = downsample_series(times, values, 500)

    assert 0.1 in kept_values
    assert kept_times[kept_values.index(0.1)] == pytest.approx(6421 * 0.01)


def test_output_is_sorted_and_within_cap():
    """Output stays ascending and never exceeds the requested cap."""
    times = [float(i) for i in range(9_999)]
    values = [math.cos(i / 3) for i in range(9_999)]

    for max_points in (10, 33, 100, 501, 1000):
        kept_times, kept_values, _ = downsample_series(times, values, max_points)
        assert len(kept_times) <= max_points
        assert len(kept_times) == len(kept_values)
        assert kept_times == sorted(kept_times)
        assert len(set(kept_times)) == len(kept_times)


def test_aggressive_cap_on_large_series():
    """`max_points=10` over 100k samples still returns real, ordered samples."""
    times = [float(i) for i in range(100_000)]
    values = [float((i * 37) % 1000) for i in range(100_000)]

    kept_times, kept_values, original_count = downsample_series(times, values, 10)

    assert original_count == 100_000
    assert len(kept_times) <= 10
    assert kept_times == sorted(kept_times)
    for time_point, value in zip(kept_times, kept_values):
        assert values[int(time_point)] == value


def test_every_returned_point_is_a_real_sample():
    """No returned value is interpolated or averaged."""
    times = [float(i) for i in range(2_000)]
    values = [float(i * i % 91) for i in range(2_000)]

    kept_times, kept_values, _ = downsample_series(times, values, 40)

    original = dict(zip(times, values))
    for time_point, value in zip(kept_times, kept_values):
        assert original[time_point] == value


def test_missing_values_are_dropped_before_bucketing():
    """NaN and None are removed rather than competing as bucket extrema."""
    times = [float(i) for i in range(600)]
    values: list[float | None] = [1.0] * 600
    values[100] = None
    values[200] = float("nan")
    values[300] = -4.0

    kept_times, kept_values, original_count = downsample_series(times, values, 50)

    assert original_count == 598
    assert 100.0 not in kept_times
    assert 200.0 not in kept_times
    assert all(value is not None and not math.isnan(value) for value in kept_values)
    assert -4.0 in kept_values


def test_missing_values_shrink_the_series_below_the_cap():
    """Dropping missing values can put a series under the cap entirely."""
    times = [0.0, 1.0, 2.0, 3.0]
    values = [1.0, None, float("nan"), 4.0]

    kept_times, kept_values, original_count = downsample_series(times, values, 3)

    assert kept_times == [0.0, 3.0]
    assert kept_values == [1.0, 4.0]
    assert original_count == 2


def test_max_points_below_two_is_rejected():
    """A cap under two cannot even hold both endpoints."""
    with pytest.raises(ValueError, match="max_points must be at least 2"):
        downsample_series([0.0, 1.0], [1.0, 2.0], 1)
