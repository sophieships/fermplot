from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.schemas.retained_inputs import FormulaReading
from app.schemas.scientific_specs import Formula
from app.services.calculated_series import linear_series, paired_series
from app.services.scalar_formula import arithmetic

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
