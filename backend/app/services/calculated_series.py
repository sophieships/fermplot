"""Exact-sample and exact-time arithmetic for a retained calculated series."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from math import isfinite
from uuid import UUID

from app.schemas.retained_inputs import FormulaReading
from app.schemas.scientific_specs import Formula
from app.services.scientific_outcomes import ReasonCode


@dataclass
class SeriesCalculation:
    rows: list[FormulaReading]
    description: str
    reason: ReasonCode | None = None


def index_readings(
    rows: list[FormulaReading], by_sample: bool, use_utc: bool
) -> dict[UUID | float | datetime, list[FormulaReading]]:
    index: dict[UUID | float | datetime, list[FormulaReading]] = defaultdict(list)
    for row in rows:
        if row.reason is not None:
            continue
        key = row.sample if by_sample else row.instant if use_utc else row.hours
        if key is None:
            row.reason = "missing_sample" if by_sample else "untimed_observation"
        else:
            index[key].append(row)
    return index


def paired_series(
    formula: Formula,
    left: list[FormulaReading],
    right: list[FormulaReading],
    unit: str,
    *,
    by_sample: bool,
    same_clock: bool,
    use_utc: bool = False,
) -> SeriesCalculation:
    """Match unique eligible partners without pooling, interpolation or time tolerance."""
    assert formula.right
    ratio = formula.operation == "series_ratio:v1"
    symbol = "÷" if ratio else "−"
    rule = "same sample" if by_sample else "same UTC instant" if use_utc else "exact time"
    result = SeriesCalculation(
        [], f"{formula.left_name} {symbol} {formula.right.name} · {rule} · inputs in {unit}"
    )
    if not by_sample and not same_clock:
        result.reason = ReasonCode.NATIVE_TIME_FRAME_INCOMPATIBLE
        return result
    a, b = index_readings(left, by_sample, use_utc), index_readings(right, by_sample, use_utc)
    for key in dict.fromkeys([*a, *b]):
        xs, ys = a[key], b[key]
        if len(xs) != 1 or len(ys) != 1:
            reason = "ambiguous_partner" if max(len(xs), len(ys)) > 1 else "unmatched"
            for row in (*xs, *ys):
                row.reason = reason
            continue
        x, y = xs[0], ys[0]
        assert x.value is not None and y.value is not None
        if ratio and not y.value:
            result.reason = ReasonCode.ZERO_DIVISOR
            x.reason = y.reason = "zero_divisor"
            continue
        value = x.value / y.value if ratio else x.value - y.value
        if not isfinite(value):
            result.reason = ReasonCode.NON_FINITE_VALUE
            continue
        result.rows.append(x.model_copy(update={"value": value}))
    return result


def linear_series(
    formula: Formula, left: list[FormulaReading], unit: str, output: str
) -> SeriesCalculation:
    """Apply the declared slope and offset in the stated units at each admitted reading."""
    assert formula.factor is not None and formula.intercept is not None
    factor_unit = "unitless" if formula.factor_unit == "1" else formula.factor_unit
    result = SeriesCalculation(
        [],
        f"{formula.left_name} ({unit}) × {formula.factor} {factor_unit}"
        f" {formula.intercept:+} {output}",
    )
    for row in left:
        if row.reason is not None or row.value is None:
            continue
        value = row.value * formula.factor + formula.intercept
        if not isfinite(value):
            result.reason = ReasonCode.NON_FINITE_VALUE
            continue
        result.rows.append(row.model_copy(update={"value": value}))
    return result
