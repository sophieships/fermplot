"""Reading one cell under its declared encoding: numbers, elapsed times, instants and units."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone

from app.core.layout_profile.grammar import (
    Elapsed,
    ElapsedHms,
    ElapsedUnit,
    TimeEncoding,
    TimestampFormat,
)
from app.core.layout_profile.refusal import (
    LAYOUT_ELAPSED_HMS_INVALID,
    NON_FINITE_VALUE,
    TIME_NOT_NUMERIC,
    VALUE_NOT_NUMERIC,
)
from app.core.numeric_cells import MISSING_MARKERS, CellReading, read_cell
from app.core.strict_timestamp import (
    TIMESTAMP_FORMAT_INVALID,
    TIMESTAMP_TIMEZONE_REQUIRED,
    TimestampParseError,
    localize_strict,
)

_HOURS_PER_UNIT: dict[ElapsedUnit, tuple[int, int]] = {
    "s": (1, 3600),
    "min": (1, 60),
    "h": (1, 1),
    "d": (24, 1),
}
_HMS = re.compile(r"(\d+):([0-5]\d):([0-5]\d)(\.\d+)?", re.ASCII)
_DAY = r"(?P<day>\d{1,2})"
_MONTH = r"(?P<month>\d{1,2})"
_YEAR = r"(?P<year>\d{4})"
_CLOCK = r" (?P<hour>\d{1,2}):(?P<minute>\d{2})"
_SECONDS = r":(?P<second>\d{2})(?P<fraction>\.\d{1,6})?"
_MERIDIEM = r" (?P<meridiem>[AaPp][Mm])"
_TIMESTAMPS: dict[TimestampFormat, re.Pattern[str]] = {
    "iso8601": re.compile(
        r"(?P<year>\d{4})-(?P<month>\d{2})-(?P<day>\d{2})[T ]"
        r"(?P<hour>\d{2}):(?P<minute>\d{2})"
        r"(?::(?P<second>\d{2})(?P<fraction>\.\d{1,6})?)?"
        r"(?P<offset>Z|[+-]\d{2}:\d{2})?",
        re.ASCII,
    ),
    "dd.mm.yyyy hh:mm:ss": re.compile(rf"{_DAY}\.{_MONTH}\.{_YEAR}{_CLOCK}{_SECONDS}", re.ASCII),
    "dd.mm.yyyy hh:mm": re.compile(rf"{_DAY}\.{_MONTH}\.{_YEAR}{_CLOCK}", re.ASCII),
    "dd/mm/yyyy hh:mm:ss": re.compile(rf"{_DAY}/{_MONTH}/{_YEAR}{_CLOCK}{_SECONDS}", re.ASCII),
    "dd/mm/yyyy hh:mm": re.compile(rf"{_DAY}/{_MONTH}/{_YEAR}{_CLOCK}", re.ASCII),
    "mm/dd/yyyy hh:mm:ss": re.compile(rf"{_MONTH}/{_DAY}/{_YEAR}{_CLOCK}{_SECONDS}", re.ASCII),
    "mm/dd/yyyy hh:mm": re.compile(rf"{_MONTH}/{_DAY}/{_YEAR}{_CLOCK}", re.ASCII),
    "mm/dd/yyyy hh:mm:ss am/pm": re.compile(
        rf"{_MONTH}/{_DAY}/{_YEAR}{_CLOCK}{_SECONDS}{_MERIDIEM}", re.ASCII
    ),
    "mm/dd/yyyy hh:mm am/pm": re.compile(rf"{_MONTH}/{_DAY}/{_YEAR}{_CLOCK}{_MERIDIEM}", re.ASCII),
    "yyyy/mm/dd hh:mm:ss": re.compile(rf"{_YEAR}/{_MONTH}/{_DAY}{_CLOCK}{_SECONDS}", re.ASCII),
}
_BRACKETS = {")": "(", "]": "["}


def is_missing(text: str, declared: frozenset[str]) -> bool:
    """Return whether a cell is a missing marker: ``read_cell``'s or a declared case-folded one."""
    folded = text.strip().casefold()
    return folded in MISSING_MARKERS or folded in declared


class CellRejected(ValueError):
    """A cell that does not fit its declared encoding; the caller names the cell.

    Attributes:
        code: The refusal code of the rule the cell broke.
        rule: What is wrong with the cell, phrased to follow its quoted text.
    """

    def __init__(self, code: str, rule: str) -> None:
        super().__init__(rule)
        self.code = code
        self.rule = rule


@dataclass(frozen=True)
class Instant:
    """A timestamp cell's UTC instant and the zone or offset that placed it."""

    utc: datetime
    timezone: str | None
    source_offset: str | None


When = float | Instant


def moment(when: When) -> float:
    """Return a comparable number for a time: hours, or seconds since the epoch."""
    return when.utc.timestamp() if isinstance(when, Instant) else when


def _read_number(text: str, decimal: str) -> tuple[CellReading, float | None]:
    reading, value = read_cell(text)
    if decimal == "." or reading in (CellReading.MISSING, CellReading.NON_FINITE):
        return reading, value
    token = text.strip()
    if "." in token:
        return CellReading.NOT_NUMERIC, None
    return read_cell(token.replace(",", "."))


def read_value(text: str, decimal: str) -> float:
    """Return the number a non-missing value cell writes with the declared decimal separator.

    Raises:
        CellRejected: ``non_finite_value`` or ``value_not_numeric``.
    """
    reading, value = _read_number(text, decimal)
    if reading is CellReading.NON_FINITE:
        raise CellRejected(NON_FINITE_VALUE, "must be a finite number")
    if value is None:
        raise CellRejected(VALUE_NOT_NUMERIC, "is not a number")
    return value


def _elapsed_hours(text: str, encoding: Elapsed, decimal: str) -> float:
    reading, value = _read_number(text, decimal)
    if reading is CellReading.NON_FINITE:
        raise CellRejected(NON_FINITE_VALUE, "must be a finite number")
    if value is None:
        raise CellRejected(TIME_NOT_NUMERIC, f"is not a number of {encoding.unit}")
    multiplier, divisor = _HOURS_PER_UNIT[encoding.unit]
    return value * multiplier / divisor


def _hms_hours(text: str) -> float:
    match = _HMS.fullmatch(text.strip())
    if match is None:
        raise CellRejected(LAYOUT_ELAPSED_HMS_INVALID, "is not elapsed time written h:mm:ss")
    hours, minutes, seconds, fraction = match.groups()
    return int(hours) + int(minutes) / 60 + (int(seconds) + float(fraction or 0)) / 3600


def _wall_time(text: str, form: TimestampFormat) -> datetime:
    match = _TIMESTAMPS[form].fullmatch(text.strip())
    if match is None:
        raise CellRejected(TIMESTAMP_FORMAT_INVALID, f"does not match the declared format {form!r}")
    parts = match.groupdict()
    hour = int(parts["hour"])
    meridiem = parts.get("meridiem")
    if meridiem is not None:
        if not 1 <= hour <= 12:
            raise CellRejected(TIMESTAMP_FORMAT_INVALID, "has an hour outside 1 to 12 with AM/PM")
        hour = hour % 12 + (12 if meridiem.casefold() == "pm" else 0)
    fraction = parts.get("fraction") or ""
    try:
        stamp = datetime(  # noqa: DTZ001 - a wall time the declared timezone places later
            int(parts["year"]),
            int(parts["month"]),
            int(parts["day"]),
            hour,
            int(parts["minute"]),
            int(parts.get("second") or 0),
            int(fraction[1:].ljust(6, "0")) if fraction else 0,
        )
    except ValueError:
        raise CellRejected(TIMESTAMP_FORMAT_INVALID, "names no real date and time") from None
    offset = parts.get("offset")
    if offset is None:
        return stamp
    if offset == "Z":
        return stamp.replace(tzinfo=UTC)
    hours, minutes = int(offset[1:3]), int(offset[4:6])
    if hours > 23 or minutes > 59:
        raise CellRejected(TIMESTAMP_FORMAT_INVALID, "has an invalid UTC offset")
    sign = -1 if offset[0] == "-" else 1
    return stamp.replace(tzinfo=timezone(sign * timedelta(hours=hours, minutes=minutes)))


def read_time(
    encoding: TimeEncoding,
    text: str,
    *,
    decimal: str,
    zone: str | None,
    row_number: int,
    column_name: str,
) -> When:
    """Return the hours or the instant a non-missing time cell writes in its encoding.

    A naive timestamp is placed in ``zone``; an offset-aware one keeps its instant.

    Raises:
        CellRejected: When the cell does not fit the encoding, or its wall time is
            naive with no zone, or falls in a DST gap or fold of the zone.
    """
    if isinstance(encoding, Elapsed):
        return _elapsed_hours(text, encoding, decimal)
    if isinstance(encoding, ElapsedHms):
        return _hms_hours(text)
    stamp = _wall_time(text, encoding.format)
    offset = stamp.utcoffset()
    if offset is not None:
        minutes = int(offset.total_seconds() // 60)
        sign = "+" if minutes >= 0 else "-"
        hours, minutes = divmod(abs(minutes), 60)
        return Instant(stamp.astimezone(UTC), None, f"{sign}{hours:02d}:{minutes:02d}")
    if zone is None:
        raise CellRejected(
            TIMESTAMP_TIMEZONE_REQUIRED, "is naive but the upload declared no IANA timezone"
        )
    try:
        utc = localize_strict(stamp, zone, raw=text, row_number=row_number, column_name=column_name)
    except TimestampParseError as exc:
        raise CellRejected(exc.code, exc.rule) from exc
    return Instant(utc, zone, None)


def bare_unit(text: str) -> str | None:
    """Return a unit cell's text without one enclosing ``(…)`` or ``[…]``, or None if blank."""
    token = text.strip()
    if len(token) >= 2 and _BRACKETS.get(token[-1]) == token[0]:
        token = token[1:-1].strip()
    return token or None


def trailing_unit(header: str) -> str | None:
    """Return the text of the ``(…)`` or ``[…]`` that ends a header cell, or None."""
    closing = header[-1:] if header else ""
    opening = _BRACKETS.get(closing)
    if opening is None:
        return None
    depth = 0
    for index in range(len(header) - 1, -1, -1):
        if header[index] == closing:
            depth += 1
        elif header[index] == opening:
            depth -= 1
            if depth == 0:
                return header[index + 1 : -1].strip() or None
    return None
