"""A workbook cell that is not text: the raw text it stores and its reading under its column."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from app.core.assay_rows import Censoring
from app.core.layout_profile.cells import (
    CellRejected,
    When,
    elapsed_in_hours,
    read_result,
    read_time,
    read_value,
)
from app.core.layout_profile.columns import (
    Elapsed,
    ElapsedDate,
    ElapsedHms,
    TimeColumn,
    TimeEncoding,
    Timestamp,
)
from app.core.layout_profile.grammar import TableLayout
from app.core.layout_profile.numbers import NONDETECTS, measurement_token, single_group, ungroup
from app.core.layout_profile.refusal import (
    LAYOUT_CELL_TYPE_MISMATCH,
    LAYOUT_DISPLAY_SCALED,
    LAYOUT_PROFILE_INVALID,
    LayoutRefusal,
)
from app.core.parse_refusal_codes import NON_FINITE_VALUE
from app.core.strict_timestamp import TimestampParseError, place_timestamp

TypedValue = bool | int | float | date | time | timedelta
_HOUR = timedelta(hours=1)
_MICROSECOND = timedelta(microseconds=1)


@dataclass(frozen=True, slots=True)
class Typed:
    """A cell calamine reads as a number, boolean, date, time of day or duration.

    Attributes:
        value: The typed value.
        raw: The text it stores as ``value_raw`` or ``time_raw``.
    """

    value: TypedValue
    raw: str
    percent_format: str | None = None


Cell = str | Typed


def _duration(span: timedelta) -> str:
    micros = span // _MICROSECOND
    seconds, fraction = divmod(abs(micros), 1_000_000)
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    tail = f".{fraction:06d}".rstrip("0") if fraction else ""
    return f"{'-' if micros < 0 else ''}PT{hours}H{minutes}M{seconds}{tail}S"


def raw_text(value: TypedValue) -> str:
    """Return a typed value's stored text.

    A number is the shortest decimal that reads back as it, a date or time of day is ISO
    8601, a duration an ISO 8601 duration in hours, minutes and seconds, a boolean
    ``TRUE`` or ``FALSE``.
    """
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float):
        text = repr(value)
        return text.removesuffix(".0")
    if isinstance(value, int):
        return str(value)
    if isinstance(value, timedelta):
        return _duration(value)
    return value.isoformat()


def _clock(span: timedelta) -> str:
    micros = span // _MICROSECOND
    seconds, fraction = divmod(abs(micros), 1_000_000)
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    tail = f".{fraction:06d}".rstrip("0") if fraction else ""
    return f"{'-' if micros < 0 else ''}{hours}:{minutes:02d}:{seconds:02d}{tail}"


def shown(value: str | TypedValue, decimal: str = ".") -> str:
    """Return a cell as the proposer reads it: text trimmed, a typed value as written text.

    A date and time is ISO 8601, a duration ``h:mm:ss``, a number its shortest decimal
    written with ``decimal``.
    """
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return f"{value.isoformat()}T00:00:00"
    if isinstance(value, time):
        return value.isoformat()
    if isinstance(value, timedelta):
        return _clock(value)
    text = raw_text(value)
    return text.replace(".", decimal) if not isinstance(value, bool) else text


def cell_text(cell: Cell) -> str:
    """Return a cell's text as written: a text cell itself, a typed cell's stored text."""
    return cell if isinstance(cell, str) else cell.raw


def typed(value: TypedValue) -> Typed:
    """Return a typed cell with its stored text."""
    return Typed(value, raw_text(value))


def _kind(value: TypedValue) -> str:
    if isinstance(value, bool):
        return "a boolean"
    if isinstance(value, int | float):
        return "a number"
    if isinstance(value, datetime):
        return "a date and time"
    if isinstance(value, date):
        return "a date"
    if isinstance(value, time):
        return "a time of day"
    return "a duration"


def _mismatch(value: TypedValue, expected: str) -> CellRejected:
    return CellRejected(LAYOUT_CELL_TYPE_MISMATCH, f"is {_kind(value)}, not {expected}")


def _number(value: TypedValue) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _reviewed(text: str, decimal: str, grouping: bool) -> str:
    if not grouping and single_group(text, decimal):
        raise CellRejected("number_group_ambiguous", "Could be a decimal or a thousands separator")
    return ungroup(text, decimal)


def cell_value(cell: Cell, decimal: str, *, grouping: bool = False) -> float:
    """Return a non-missing value cell's number: a typed number as stored, text as written.

    Raises:
        CellRejected: ``layout_cell_type_mismatch`` for a typed cell that is not a number,
            or the codes of :func:`read_value`.
    """
    if isinstance(cell, str):
        return read_value(_reviewed(cell, decimal, grouping), decimal)
    number = _number(cell.value)
    if number is None:
        raise _mismatch(cell.value, "a number")
    if cell.percent_format is not None:
        number = float(Decimal(cell.raw).scaleb(2))
    if not math.isfinite(number):
        raise CellRejected(NON_FINITE_VALUE, "must be a finite number")
    return number


def cell_result(
    cell: Cell, decimal: str, *, grouping: bool = False
) -> tuple[float, Censoring | None]:
    """Return a non-missing analyte cell's number and censoring; only text states a bound.

    Raises:
        CellRejected: The codes of :func:`cell_value`.
    """
    if isinstance(cell, str):
        return read_result(_reviewed(cell, decimal, grouping), decimal)
    return cell_value(cell, decimal), None


def measurement(
    cell: Cell,
    decimal: str,
    unit: str | None,
    *,
    grouping: bool = False,
    percent_column: bool = False,
) -> tuple[float, str | None]:
    """Read a measured value in its displayed unit, withholding limits from arithmetic."""
    if isinstance(cell, str) and cell.strip().casefold() in NONDETECTS:
        raise CellRejected("not_detected", "Not detected")
    percent = (
        cell.rstrip().endswith("%") if isinstance(cell, str) else cell.percent_format is not None
    )
    if percent_column and not percent:
        raise CellRejected(LAYOUT_DISPLAY_SCALED, "Plain number in a column with Excel percentages")
    if percent:
        if unit not in (None, "%", "percent", "pct"):
            raise CellRejected(LAYOUT_DISPLAY_SCALED, "Percent conflicts with the column unit")
        unit = "%"
        if isinstance(cell, str):
            cell = measurement_token(cell)
    value, bound = cell_result(cell, decimal, grouping=grouping)
    if bound == "left":
        raise CellRejected("below_detection", "Below the reporting limit")
    if bound == "right":
        raise CellRejected("above_detection", "Above the reporting limit")
    return value, unit


def _span_hours(value: TypedValue) -> float | None:
    if isinstance(value, timedelta):
        return value / _HOUR
    if isinstance(value, time):
        return (
            timedelta(
                hours=value.hour,
                minutes=value.minute,
                seconds=value.second,
                microseconds=value.microsecond,
            )
            / _HOUR
        )
    return None


def cell_time(
    encoding: TimeEncoding,
    cell: Cell,
    *,
    decimal: str,
    grouping: bool = False,
    zone: str | None,
    row_number: int,
    column_name: str,
) -> When:
    """Return the hours or the instant a non-missing time cell holds under its encoding.

    A typed duration or time of day is its true length in an elapsed column; a typed
    number is read in the declared unit; a typed date or date and time is a naive wall
    time placed in ``zone``. Text is read by :func:`read_time`. An ``elapsed_date`` column
    reads only text.

    Raises:
        CellRejected: ``layout_cell_type_mismatch`` for a typed cell the encoding does not
            take, or the codes of :func:`read_time`.
    """
    if isinstance(encoding, Timestamp) and encoding.format in {
        "excel_1900",
        "excel_1904",
        "unix_s",
        "unix_ms",
    }:
        if isinstance(cell, Typed) and _number(cell.value) is not None:
            cell, decimal = cell.raw, "."
    if isinstance(cell, str):
        return read_time(
            encoding,
            _reviewed(cell, decimal, grouping) if isinstance(encoding, Elapsed) else cell,
            decimal=decimal,
            zone=zone,
            row_number=row_number,
            column_name=column_name,
        )
    value = cell.value
    if isinstance(encoding, ElapsedDate):
        # Calamine reads a serial below 1 as a time of day and counts serials below 61 from
        # 1899-12-31, the rest from 1899-12-30, so a typed cell counts from no one epoch.
        raise _mismatch(value, "a date and time written as text")
    if isinstance(encoding, Elapsed | ElapsedHms):
        hours = _span_hours(value)
        if hours is not None:
            return hours
        number = _number(value)
        if isinstance(encoding, ElapsedHms):
            raise _mismatch(value, "a duration")
        if number is None:
            raise _mismatch(value, f"a number of {encoding.unit} or a duration")
        return elapsed_in_hours(number, encoding.unit)
    if isinstance(value, datetime):
        stamp = value
    elif isinstance(value, date):
        stamp = datetime.combine(value, time())
    else:
        raise _mismatch(value, "a date and time")
    try:
        return place_timestamp(
            stamp, zone, raw=cell.raw, row_number=row_number, column_name=column_name
        )
    except TimestampParseError as exc:
        raise CellRejected(exc.code, exc.rule) from exc


def check_epoch(profile: TableLayout, date1904: bool, name: str) -> None:
    other = "excel_1900" if date1904 else "excel_1904"
    for column in profile.columns:
        if (
            isinstance(column, TimeColumn)
            and isinstance(column.time, Timestamp)
            and column.time.format == other
        ):
            raise LayoutRefusal(
                LAYOUT_PROFILE_INVALID,
                "This workbook counts dates from a different year. Review its dates again.",
                {"sheet": name},
            )
