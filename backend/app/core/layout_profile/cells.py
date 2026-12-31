"""Reading one cell under its declared encoding: numbers, elapsed times, instants and units."""

from __future__ import annotations

import math
import re
from datetime import UTC, date, datetime, time, timedelta

from app.core.assay_rows import Censoring
from app.core.layout_profile.columns import (
    Elapsed,
    ElapsedDate,
    ElapsedHms,
    ElapsedUnit,
    TimeEncoding,
    Timestamp,
    TimestampFormat,
)
from app.core.layout_profile.numbers import header_parts, ungroup
from app.core.layout_profile.refusal import LAYOUT_ELAPSED_HMS_INVALID
from app.core.numeric_cells import MISSING_MARKERS, CellReading, read_cell
from app.core.parse_refusal_codes import NON_FINITE_VALUE, TIME_NOT_NUMERIC, VALUE_NOT_NUMERIC
from app.core.strict_timestamp import (
    TIMESTAMP_FORMAT_INVALID,
    ParsedTimestamp,
    TimestampParseError,
    parse_iso,
    place_timestamp,
)

_HOURS_PER_UNIT: dict[ElapsedUnit, tuple[int, int]] = {
    "s": (1, 3600),
    "min": (1, 60),
    "h": (1, 1),
    "d": (24, 1),
}
_HMS = re.compile(r"(\d+):([0-5]\d)(?::([0-5]\d)(\.\d+)?)?", re.ASCII)
_DAY = r"(?P<day>\d{1,2})"
_MONTH = r"(?P<month>\d{1,2})"
_YEAR = r"(?P<year>\d{4})"
_CLOCK = r" +(?P<hour>\d{1,2}):(?P<minute>\d{2})"
_SECONDS = r":(?P<second>\d{2})(?P<fraction>\.\d{1,6})?"
_MERIDIEM = r" (?P<meridiem>[AaPp][Mm])"
_LOCAL_YEAR = r"(?P<year>\d{4}|\d{2})"
_SEP = r"(?P<separator>[./-])"
_TIME = (
    rf"(?:[ T]+(?P<hour>\d{{1,2}}):(?P<minute>\d{{2}})(?:{_SECONDS})? *(?P<meridiem>[AaPp][Mm])?)?"
)
TIMESTAMP_PATTERNS: dict[TimestampFormat, re.Pattern[str]] = {
    "day_first": re.compile(rf"{_DAY}{_SEP}{_MONTH}(?P=separator){_LOCAL_YEAR}{_TIME}", re.ASCII),
    "month_first": re.compile(rf"{_MONTH}{_SEP}{_DAY}(?P=separator){_LOCAL_YEAR}{_TIME}", re.ASCII),
    "year_first": re.compile(rf"{_LOCAL_YEAR}{_SEP}{_MONTH}(?P=separator){_DAY}{_TIME}", re.ASCII),
    "dd.mm.yyyy hh:mm:ss": re.compile(rf"{_DAY}\.{_MONTH}\.{_YEAR}{_CLOCK}{_SECONDS}", re.ASCII),
    "mm/dd/yyyy hh:mm:ss am/pm": re.compile(
        rf"{_MONTH}/{_DAY}/{_YEAR}{_CLOCK}{_SECONDS}{_MERIDIEM}", re.ASCII
    ),
    "mm/dd/yyyy hh:mm": re.compile(rf"{_MONTH}/{_DAY}/{_YEAR}{_CLOCK}", re.ASCII),
}
_BRACKETS = {")": "(", "]": "["}
_BOUNDS: dict[str, Censoring] = {"<": "left", "≤": "left", ">": "right", "≥": "right"}
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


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


When = float | ParsedTimestamp


def moment(when: When) -> float:
    """Return a comparable number for a time: hours, or whole microseconds since the epoch."""
    if isinstance(when, ParsedTimestamp):
        return (when.utc - _EPOCH) // timedelta(microseconds=1)
    return when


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


def read_result(text: str, decimal: str) -> tuple[float, Censoring | None]:
    """Return the number a non-missing result cell writes, and its censoring.

    A leading ``<`` or ``≤`` makes the number after it a reporting
    bound the true value is below (``left``), and ``>`` or ``≥`` one it is above
    (``right``). The number reads as :func:`read_value` reads a cell.

    Raises:
        CellRejected: ``non_finite_value`` or ``value_not_numeric``.
    """
    token = text.strip()
    censoring = _BOUNDS.get(token[:1])
    if censoring is None:
        return read_value(text, decimal), None
    return read_value(token[1:], decimal), censoring


def elapsed_in_hours(value: float, unit: ElapsedUnit) -> float:
    """Return a finite number of elapsed ``unit`` in hours.

    Raises:
        CellRejected: ``non_finite_value`` when the number or its hours are not finite.
    """
    if not math.isfinite(value):
        raise CellRejected(NON_FINITE_VALUE, "must be a finite number")
    multiplier, divisor = _HOURS_PER_UNIT[unit]
    hours = value * multiplier / divisor
    if not math.isfinite(hours):
        raise CellRejected(NON_FINITE_VALUE, f"is too many {unit} to hold as a number of hours")
    return hours


def _elapsed_hours(text: str, encoding: Elapsed, decimal: str) -> float:
    reading, value = _read_number(ungroup(text, decimal), decimal)
    if reading is CellReading.NON_FINITE:
        raise CellRejected(NON_FINITE_VALUE, "must be a finite number")
    if value is None:
        raise CellRejected(TIME_NOT_NUMERIC, f"is not a number of {encoding.unit}")
    return elapsed_in_hours(value, encoding.unit)


def _hms_hours(text: str) -> float:
    match = _HMS.fullmatch(text.strip())
    if match is None:
        raise CellRejected(LAYOUT_ELAPSED_HMS_INVALID, "is not elapsed time written h:mm:ss")
    hours, minutes, seconds, fraction = match.groups()
    total = float(hours) + int(minutes) / 60 + (int(seconds or 0) + float(fraction or 0)) / 3600
    if not math.isfinite(total):
        raise CellRejected(LAYOUT_ELAPSED_HMS_INVALID, "has too many hours to hold as a number")
    return total


def _wall_time(text: str, form: TimestampFormat) -> datetime:
    match = TIMESTAMP_PATTERNS[form].fullmatch(text)
    if match is None:
        raise CellRejected(TIMESTAMP_FORMAT_INVALID, f"does not match the declared format {form!r}")
    parts = match.groupdict()
    year = int(parts["year"])
    if len(parts["year"]) == 2:
        year += 2000 if year < 30 else 1900
    hour = int(parts["hour"] or 0)
    meridiem = parts.get("meridiem")
    if meridiem is not None:
        if not 1 <= hour <= 12:
            raise CellRejected(TIMESTAMP_FORMAT_INVALID, "has an hour outside 1 to 12 with AM/PM")
        hour = hour % 12 + (12 if meridiem.casefold() == "pm" else 0)
    if hour > 23 or int(parts["minute"] or 0) > 59 or int(parts.get("second") or 0) > 59:
        raise CellRejected(TIMESTAMP_FORMAT_INVALID, "is outside the clock range")
    fraction = parts.get("fraction") or ""
    try:
        stamp = datetime(  # noqa: DTZ001 - a wall time the declared timezone places later
            year,
            int(parts["month"]),
            int(parts["day"]),
            hour,
            int(parts["minute"] or 0),
            int(parts.get("second") or 0),
            int(fraction[1:].ljust(6, "0")) if fraction else 0,
        )
    except ValueError:
        raise CellRejected(
            "timestamp_calendar_invalid",
            "is not a calendar date and time in this order. Check the date order",
        ) from None
    return stamp


def _serial_date(raw: str, decimal: str, *, date1904: bool) -> datetime:
    serial = read_value(raw, decimal)
    if not 0 <= serial < 2_958_466 or (not date1904 and 60 <= serial < 61):
        raise CellRejected(TIMESTAMP_FORMAT_INVALID, "is not a valid Excel date")
    # Excel reserves serial 60 for a nonexistent leap day in the 1900 system.
    epoch = date(1904, 1, 1) if date1904 else date(1899, 12, 31 if serial < 60 else 30)
    try:
        return datetime.combine(epoch, time()) + timedelta(days=serial)
    except OverflowError:
        raise CellRejected(TIMESTAMP_FORMAT_INVALID, "is outside the Excel date range") from None


def clock_zone(encoding: TimeEncoding, headers: tuple[str, ...], zone: str | None) -> str | None:
    if isinstance(encoding, Timestamp) and encoding.clock_column is not None:
        if re.search(r"(?<![a-z])(?:UTC|GMT)(?![a-z])", headers[encoding.clock_column], re.I):
            return "UTC"
    return zone


def join_clock(day: str, clock: str) -> str:
    return f"{day.strip().removesuffix('T00:00:00')} {clock.strip()}"


def _since_epoch(stamp: datetime, epoch: date) -> float:
    """Return the hours from ``epoch``'s midnight to a wall time with no offset.

    Raises:
        CellRejected: ``timestamp_format_invalid`` when the time carries an offset.
    """
    if stamp.tzinfo is not None:
        raise CellRejected(
            TIMESTAMP_FORMAT_INVALID, "carries an offset, which an epoch count lacks"
        )
    return (stamp - datetime.combine(epoch, time())) / timedelta(hours=1)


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

    A naive timestamp is placed in ``zone``; an offset-aware one keeps its instant. An
    ``elapsed_date`` cell is the hours from its epoch.

    Raises:
        CellRejected: When the cell does not fit the encoding, or its wall time is
            naive with no zone, or falls in a DST gap or fold of the zone.
    """
    if isinstance(encoding, Elapsed):
        return _elapsed_hours(text, encoding, decimal)
    if isinstance(encoding, ElapsedHms):
        if encoding.minutes_first is True and text.count(":") == 1:
            return _hms_hours(text) / 60
        return _hms_hours(text)
    raw = text.strip()
    try:
        if isinstance(encoding, Timestamp) and encoding.clock_column is not None and ":" not in raw:
            raise CellRejected(TIMESTAMP_FORMAT_INVALID, "has no time of day")
        if encoding.format in {"unix_s", "unix_ms"}:
            seconds = read_value(raw, decimal) / (1000 if encoding.format == "unix_ms" else 1)
            if not 946684800 <= seconds < 4133980800:
                raise CellRejected(TIMESTAMP_FORMAT_INVALID, "is outside 2000–2100 in Unix time")
            stamp = datetime.fromtimestamp(seconds, UTC)
        elif encoding.format in {"excel_1900", "excel_1904"}:
            stamp = _serial_date(raw, decimal, date1904=encoding.format == "excel_1904")
        elif encoding.format == "iso8601":
            stamp = parse_iso(raw, row_number=row_number, column_name=column_name)
        else:
            stamp = _wall_time(raw, encoding.format)
        if isinstance(encoding, ElapsedDate):
            return _since_epoch(stamp, encoding.epoch)
        return place_timestamp(stamp, zone, raw=raw, row_number=row_number, column_name=column_name)
    except TimestampParseError as exc:
        raise CellRejected(exc.code, exc.rule) from exc


def bare_unit(text: str) -> str | None:
    """Return a unit cell's text without one enclosing ``(…)`` or ``[…]``, or None if blank."""
    token = text.strip()
    if len(token) >= 2 and _BRACKETS.get(token[-1]) == token[0]:
        token = token[1:-1].strip()
    return token or None


def trailing_unit(header: str) -> str | None:
    """Return the text of the ``(…)`` or ``[…]`` that ends a header cell, or None."""
    header = header_parts(header)[0]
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
