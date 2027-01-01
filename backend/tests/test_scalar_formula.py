from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.schemas.retained_inputs import FormulaReading
from app.schemas.scientific_specs import Formula
from app.services.calculated_series import linear_series, paired_series
from app.services.scalar_formula import arithmetic
from app.services.timed_calculations import concentration_area, observed_threshold, point_change

pytestmark = pytest.mark.reference


@pytest.mark.parametrize(
    ("operation", "expected"),
    [
        ("sum:v1", 14),
        ("difference:v1", 6),
        ("ratio:v1", 2.5),
        ("scale:v1", 40),
    ],
)
def test_arithmetic_on_declared_numbers(operation, expected):
    assert arithmetic(operation, 10.0, 4.0) == expected


def test_zero_divisor_has_no_value():
    assert arithmetic("ratio:v1", 10.0, 0.0) == "zero_divisor"


def _reading(time, value, reason=None, sample=None):
    return FormulaReading(hours=time, value=value, sample=sample, reason=reason)


@pytest.mark.parametrize(
    ("operation", "expected"), [("series_ratio:v1", 2.5), ("series_difference:v1", 6)]
)
def test_exact_pairs_leave_unmatched_and_censored_readings_out(operation, expected):
    unit = uuid4()
    formula = Formula.model_validate(
        {
            "operation": operation,
            "left_name": "Product",
            "input_unit_id": unit,
            "right": {
                "name": "Substrate",
                "input": {"metric_id": uuid4(), "source_kind": "measurements"},
                "unit_id": unit,
                "quality": ["good"],
                "window": {"kind": "all"},
                "method": "last:v1",
            },
        }
    )
    left = [_reading(0, 10), _reading(1, 20), _reading(2, 30)]
    right = [_reading(0, 4), _reading(1, None, "result_censored"), _reading(3, 6)]
    result = paired_series(formula, left, right, "g/L", by_sample=False, same_clock=True)
    assert [(p.hours, p.value) for p in result.rows] == [(0, expected)]
    assert [p.reason for p in left + right] == [
        None,
        "unmatched",
        "unmatched",
        None,
        "result_censored",
        "unmatched",
    ]
    one, two = uuid4(), uuid4()
    paired = paired_series(
        formula,
        [_reading(None, 10, sample=one)],
        [_reading(None, 4, sample=one), _reading(None, 2, sample=two)],
        "g/L",
        by_sample=True,
        same_clock=False,
    )
    assert [p.value for p in paired.rows] == [expected]

    a, b = _reading(0, 10), _reading(0, 4)
    a.instant = datetime(2026, 1, 1, tzinfo=UTC)
    b.instant = datetime(2026, 1, 2, tzinfo=UTC)
    unequal = paired_series(
        formula, [a], [b], "g/L", by_sample=False, same_clock=True, use_utc=True
    )
    assert unequal.rows == []
    assert a.reason == b.reason == "unmatched"


def test_linear_calibration_with_offset_keeps_negative_values():
    formula = Formula(
        operation="linear:v1",
        input_unit_id=uuid4(),
        left_name="OD600",
        factor=0.5,
        factor_unit="g/L per OD",
        intercept=-0.25,
    )
    result = linear_series(formula, [_reading(0, 0), _reading(2, 3)], "AU", "g/L")
    assert [p.value for p in result.rows] == [-0.25, 1.25]


@pytest.mark.parametrize(
    ("operation", "expected"),
    [
        ("change:v1", 6),
        ("log_change:v1", 1.3862943611198906),
        ("two_point_rate:v1", 3),
        ("two_point_log_rate:v1", 0.6931471805599453),
    ],
)
def test_two_exact_readings(operation, expected):
    rows = [_reading(3, 8), _reading(1, 2)]
    assert point_change(operation, 1, 3, rows) == pytest.approx(expected)


def test_net_change_of_two_counters():
    first = point_change("change:v1", 1, 3, [_reading(1, 2), _reading(3, 8)])
    second = point_change("change:v1", 1, 3, [_reading(1, 3), _reading(3, 7)])
    assert isinstance(first, float) and isinstance(second, float)
    assert arithmetic("difference:v1", first, second) == 2


def test_no_substitution_at_requested_time():
    rows = [_reading(1, 2), _reading(3, 8), _reading(4, 10)]
    assert point_change("change:v1", 1, 2, rows) == "endpoint_missing"
    assert point_change("change:v1", 1, 3, rows + [_reading(3, 7)]) == "tied_winning_time"
    assert (
        point_change("log_change:v1", 0, 1, rows + [_reading(0, 0)])
        == "positive_endpoints_required"
    )


@pytest.mark.parametrize(
    ("operation", "expected"),
    [("first_reach:v1", 2), ("episodes:v1", 2), ("duration:v1", 3), ("after_peak:v1", 7)],
)
def test_observed_threshold_methods(operation, expected):
    rows = [_reading(0, 2), _reading(2, 5), _reading(5, 5), _reading(7, 3), _reading(9, 5)]
    assert observed_threshold(operation, list(reversed(rows)), 5, "at_least", 3) == expected


def test_observed_duration_never_skips_a_gap():
    rows = [_reading(1, 8), _reading(4, 9)]
    assert observed_threshold("duration:v1", rows, 5, "above", 2) == "calculation_gap"
    rows.append(_reading(2, None, "result_censored"))
    assert observed_threshold("duration:v1", rows, 5, "above", 3) == "incomplete_sequence"


def test_trapezoids_on_irregular_readings_without_volume():
    rows = [_reading(0, 2), _reading(12, 4), _reading(36, 6)]
    assert concentration_area(rows, 24, days=True) == 6.5
    assert concentration_area(rows, 24, days=False) == 156
    assert concentration_area(rows, 23, days=False) == "calculation_gap"
