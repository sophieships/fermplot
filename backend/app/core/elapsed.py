"""Run-relative elapsed time: hours from an origin, in Python and as PostgreSQL expressions."""

import math
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from fractions import Fraction

from sqlalchemy import ColumnElement, Float, SQLColumnExpression, func, type_coerce

from app.kernel.refusals import Refusal, RefusalKind


def elapsed_hours(instant: datetime, origin: datetime) -> float:
    """Return the hours from ``origin`` to ``instant``."""
    return (instant - origin).total_seconds() / 3600.0


def exact_time_distance(hours: float, target: Fraction) -> Fraction:
    """Measure the absolute distance between binary64 coordinates without rounding."""
    return abs(Fraction(hours) - target)


def event_match_bounds(
    time_hours: float, tolerance_hours: float, selection: str
) -> tuple[Fraction, Fraction]:
    """Return exact inclusive bounds for an observation matched to an event."""
    event, tolerance = Fraction(time_hours), Fraction(tolerance_hours)
    return (
        event if selection == "next" else event - tolerance,
        event if selection == "prior" else event + tolerance,
    )


def elapsed_hours_sql(
    instant: SQLColumnExpression[datetime | None],
    origin: datetime,
) -> ColumnElement[float | None]:
    """Build the PostgreSQL expression for the hours from ``origin`` to ``instant``."""
    return type_coerce(func.extract("epoch", instant - origin) / 3600.0, Float)


def project_instant(hours: float, origin: datetime) -> datetime:
    """Place elapsed hours on ``origin`` with PostgreSQL interval-multiplication precision."""
    # PostgreSQL rounds the interval microseconds after binary64 multiplication;
    # timedelta(hours=...) rounds differently at some fractional microseconds.
    return origin.astimezone(UTC) + timedelta(microseconds=round(hours * 3_600_000_000))


def elapsed_origin(
    base: datetime | None, instants: Iterable[datetime], *, declared: bool
) -> datetime | None:
    """Return the origin a producer measures hours from.

    A declared origin wins. Otherwise the earliest instant replaces ``base`` when it is
    earlier, or when there is no base.
    """
    if declared:
        return base
    earliest = min(instants, default=None)
    if earliest is not None and (base is None or earliest < base):
        return earliest
    return base


INVALID_RUN_FILTER = "invalid_run_filter"


class InvalidRunFilter(Refusal):
    """A run discovery filter value was refused; the message says which and why."""

    def __init__(self, message: str) -> None:
        super().__init__(RefusalKind.INVALID, INVALID_RUN_FILTER, message=message)


def parse_day_bound(value: str | None, field: str, *, end_of_day: bool = False) -> datetime | None:
    """Parse a ``started_*`` bound as UTC, treating a date-only value as a whole day.

    ``run_start_ts_utc`` is timestamptz, so a naive bound would be read in the session's
    zone. A date-only upper bound advances to the following midnight (applied exclusively).
    """
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise InvalidRunFilter(f"{field} must be an ISO 8601 date or datetime") from exc
    date_only = len(value.strip()) == 10
    if date_only and end_of_day:
        parsed += timedelta(days=1)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _hour_window_refusal(message: str) -> Refusal:
    return Refusal(RefusalKind.INVALID, "invalid_hour_window", message=message)


def validate_hour_window(start_hours: float | None, end_hours: float | None) -> None:
    """Refuse an hour window with a non-finite bound or a start after its end.

    Raises:
        Refusal: ``422 invalid_hour_window`` whose message names the refused bound.
    """
    for name, bound in (("start_hours", start_hours), ("end_hours", end_hours)):
        if bound is not None and not math.isfinite(bound):
            raise _hour_window_refusal(f"{name} must be finite")
    if start_hours is not None and end_hours is not None and start_hours > end_hours:
        raise _hour_window_refusal("start_hours must be less than or equal to end_hours")
