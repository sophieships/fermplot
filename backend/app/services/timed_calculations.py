"""Calculations at measured native times, without resampling."""

import math
from itertools import pairwise

from app.schemas.retained_inputs import FormulaReading
from app.services.balance.kernel import trapezoid_step
from app.services.scientific_outcomes import ReasonCode

_RATE_BASES = {"g/L", "L", "kg", "AU", "10^6 cells/mL", "cells/L", "g", "mM"}


def point_unit(operation: str, basis: str) -> str | None:
    if operation == "two_point_log_rate:v1":
        return "1/h"
    if operation == "log_change:v1":
        return "1"
    if operation == "two_point_rate:v1":
        return f"{basis}/h" if basis in _RATE_BASES else None
    return basis


def point_change(
    operation: str, start: float, end: float, rows: list[FormulaReading]
) -> float | ReasonCode:
    """Use only the unique admitted readings at the two specified coordinates."""
    endpoints = []
    for hour in (start, end):
        values = [
            r.value for r in rows if r.reason is None and r.hours == hour and r.value is not None
        ]
        if not values:
            return ReasonCode.ENDPOINT_MISSING
        if len(values) > 1:
            return ReasonCode.TIED_WINNING_TIME
        endpoints.append(values[0])
    a, b = endpoints
    if operation in {"log_change:v1", "two_point_log_rate:v1"}:
        if min(a, b) <= 0:
            return ReasonCode.POSITIVE_ENDPOINTS_REQUIRED
        change = math.log(b) - math.log(a)
    else:
        change = b - a
    if operation in {"two_point_rate:v1", "two_point_log_rate:v1"}:
        change /= end - start
    return change if math.isfinite(change) else ReasonCode.NON_FINITE_VALUE


def meets(value: float, threshold: float, comparison: str) -> bool:
    return {
        "at_least": value >= threshold,
        "above": value > threshold,
        "below": value < threshold,
        "at_most": value <= threshold,
    }[comparison]


def observed_threshold(
    operation: str,
    rows: list[FormulaReading],
    threshold: float | None,
    comparison: str | None,
    gap: float | None,
) -> float | ReasonCode:
    """Measure events at observed instants and exposure between consecutive positive checks."""
    data = timed_rows(rows)
    if isinstance(data, ReasonCode):
        return data
    if operation == "after_peak:v1":
        peak = max(value for _, value in data)
        time = next(hour for hour, value in data if value == peak)
        return next(
            (hour for hour, value in data if hour > time and value < peak),
            ReasonCode.THRESHOLD_NOT_REACHED,
        )
    assert threshold is not None and comparison is not None
    hits = [(hour, meets(value, threshold, comparison)) for hour, value in data]
    if operation == "first_reach:v1":
        return next((hour for hour, hit in hits if hit), ReasonCode.THRESHOLD_NOT_REACHED)
    if operation == "episodes:v1":
        return float(sum(hit and (i == 0 or not hits[i - 1][1]) for i, (_, hit) in enumerate(hits)))
    assert gap is not None
    if len(data) < 2:
        return ReasonCode.INSUFFICIENT_OBSERVATIONS
    elapsed = 0.0
    for (a, x), (b, y) in pairwise(hits):
        if b - a > gap:
            return ReasonCode.CALCULATION_GAP
        if x and y:
            elapsed += b - a
    return elapsed


def timed_rows(rows: list[FormulaReading]) -> list[tuple[float, float]] | ReasonCode:
    data = []
    for row in rows:
        if row.reason == "outside_window":
            continue
        if row.reason is not None or row.hours is None or row.value is None:
            return ReasonCode.INCOMPLETE_SEQUENCE
        data.append((row.hours, row.value))
    if not data:
        return ReasonCode.NO_ELIGIBLE_OBSERVATIONS
    data.sort()
    if any(a[0] == b[0] for a, b in pairwise(data)):
        return ReasonCode.REPEATED_TIME
    return data


def concentration_area(
    rows: list[FormulaReading],
    gap: float,
    days: bool,
    *,
    qualifying: set[float] | None = None,
) -> float | ReasonCode:
    """Integrate over the actual measured span only, with one explicit bracket limit."""
    data = timed_rows(rows)
    if isinstance(data, ReasonCode):
        return data
    if len(data) < 2:
        return ReasonCode.INSUFFICIENT_OBSERVATIONS
    total = 0.0
    for (a, x), (b, y) in pairwise(data):
        if b - a > gap:
            return ReasonCode.CALCULATION_GAP
        if qualifying is not None and (a not in qualifying or b not in qualifying):
            continue
        total += trapezoid_step(b - a, x, y)
    if not math.isfinite(total):
        return ReasonCode.NON_FINITE_VALUE
    return total / 24 if days else total
