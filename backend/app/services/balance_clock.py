"""Microsecond coordinates for comparing retained balance observations."""

import math
from datetime import datetime, timedelta
from fractions import Fraction

MICROSECONDS_PER_HOUR = 3_600_000_000


def time_key(hours: float | None) -> int | None:
    """Round an elapsed coordinate to the nearest microsecond."""
    if hours is None or not math.isfinite(hours):
        return None
    return round(Fraction(hours) * MICROSECONDS_PER_HOUR)


def balance_hours(
    hours: float | None,
    instant: datetime | None = None,
    origin: datetime | None = None,
) -> float | None:
    """Return hours on the run clock, preferring an exact difference of two instants."""
    if instant is not None and origin is not None:
        key = (instant - origin) // timedelta(microseconds=1)
    else:
        key = time_key(hours)
    return None if key is None else key / MICROSECONDS_PER_HOUR
