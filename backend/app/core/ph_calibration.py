"""Evaluate inline pH readings against the run's declared buffer span."""

from decimal import Decimal
from math import isfinite

from app.schemas.ph_calibration import OutsideCalibratedSpanNote


def ph_span(metric_code: str, buffers: list[Decimal] | None) -> tuple[Decimal, Decimal] | None:
    """Return the inclusive buffer span for the canonical inline pH metric."""
    return (
        (min(buffers), max(buffers))
        if metric_code == "ph" and buffers is not None and len(buffers) != 0
        else None
    )


def outside_calibrated_span(
    value: float, span: tuple[Decimal, Decimal]
) -> OutsideCalibratedSpanNote | None:
    """Return the advisory note for a finite pH reading outside the buffer span."""
    lower, upper = span
    if isfinite(value) and not lower <= Decimal(str(value)) <= upper:
        return OutsideCalibratedSpanNote(lower_ph=lower, upper_ph=upper)
    return None
