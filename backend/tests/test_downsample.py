"""Unit tests for the extrema-preserving series downsampler."""

import json
import math
from pathlib import Path
from uuid import UUID

import pytest

from app.services.downsample import downsample_series


_BOUNDED_SELECTION_FIXTURE = (
    Path(__file__).resolve().parents[2]
    / "docs"
    / "contracts"
    / "fixtures"
    / "run-data-bounded-selection.json"
)
with _BOUNDED_SELECTION_FIXTURE.open(encoding="utf-8") as fixture_file:
    _fixture = json.load(fixture_file)
_FIXTURE_ROW_FIELDS = _fixture["row_fields"]
_BOUNDED_SELECTION_CASES = _fixture["cases"]


class _MeasurementTime(float):
    """Float timestamp that keeps the source measurement ID observable."""

    measurement_id: str

    def __new__(cls, value: float, measurement_id: str):
        instance = super().__new__(cls, value)
        instance.measurement_id = measurement_id
        return instance


def _filtered_fixture_rows(case):
    rows = [dict(zip(_FIXTURE_ROW_FIELDS, row, strict=True)) for row in case["rows"]]
    filters = case["filters"]
    filtered = []
    for row in rows:
        if filters["quality"] is not None and row["quality"] not in filters["quality"]:
            continue
        if filters["start_hours"] is not None and row["time_hours"] < filters["start_hours"]:
            continue
        if filters["end_hours"] is not None and row["time_hours"] > filters["end_hours"]:
            continue
        filtered.append(row)
    return sorted(
        filtered,
        key=lambda row: (row["time_hours"], UUID(row["measurement_id"])),
    )


def _fixture_value(value):
    return float("nan") if value == "NaN" else value


@pytest.mark.parametrize(
    "case",
    _BOUNDED_SELECTION_CASES,
    ids=[case["name"] for case in _BOUNDED_SELECTION_CASES],
)
def test_bounded_selection_contract_fixture_matches_downsample_series(case):
    """Every canonical fixture case retains its exact expected measurement IDs."""
    rows = _filtered_fixture_rows(case)
    times = [
        _MeasurementTime(row["time_hours"], row["measurement_id"])
        for row in rows
    ]
    values = [_fixture_value(row["value_numeric"]) for row in rows]

    kept_times, _, original_count = downsample_series(times, values, case["max_points"])

    retained_ids = [time.measurement_id for time in kept_times]
    expected = case["expected"]
    assert retained_ids == expected["retained_ids"]
    assert original_count == expected["original_point_count"]
    assert len(retained_ids) == expected["returned_point_count"]
    assert (original_count > case["max_points"]) is expected["downsampled"]
    if "retained_source_indices" in expected:
        ordered_ids = expected["ordered_plottable_ids"]
        assert [ordered_ids.index(measurement_id) for measurement_id in retained_ids] == expected[
            "retained_source_indices"
        ]

    if case["name"] == "duplicate_timestamp_reverse_insertion_uuid_order":
        duplicate_times = {
            row[1]
            for row in case["rows"]
            if sum(candidate[1] == row[1] for candidate in case["rows"]) > 1
        }
        assert len(duplicate_times) == 1
        inserted_duplicate_ids = [
            row[0]
            for row in case["rows"]
            if row[1] in duplicate_times
        ]
        assert inserted_duplicate_ids == sorted(inserted_duplicate_ids, key=UUID, reverse=True)

    if any(row[2] == "NaN" for row in case["rows"]):
        assert any(math.isnan(value) for value in values if isinstance(value, float))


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


def test_infinite_values_are_dropped_before_bucketing():
    """An infinity must not be retained as a bucket extremum.

    It is always the minimum or maximum of whichever bucket holds it, so a
    NaN-only guard would guarantee its survival at the expense of real readings.
    """
    times = [float(i) for i in range(600)]
    values: list[float | None] = [1.0] * 600
    values[100] = float("inf")
    values[200] = float("-inf")
    values[300] = -4.0

    kept_times, kept_values, original_count = downsample_series(times, values, 50)

    assert original_count == 598
    assert 100.0 not in kept_times
    assert 200.0 not in kept_times
    assert all(math.isfinite(value) for value in kept_values)
    assert -4.0 in kept_values


def test_non_finite_times_are_dropped_with_their_values():
    """A sample with no usable position on the axis cannot be bucketed at all."""
    times = [0.0, float("inf"), float("nan"), 3.0]
    values = [1.0, 2.0, 3.0, 4.0]

    kept_times, kept_values, original_count = downsample_series(times, values, 3)

    assert kept_times == [0.0, 3.0]
    assert kept_values == [1.0, 4.0]
    assert original_count == 2


def test_a_series_of_only_non_finite_samples_returns_nothing():
    """Every sample being unusable is an empty series, not a crash."""
    kept_times, kept_values, original_count = downsample_series(
        [float("inf"), 1.0], [2.0, float("nan")], 2
    )

    assert kept_times == []
    assert kept_values == []
    assert original_count == 0
