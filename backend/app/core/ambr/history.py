"""Reader for ambr250 ``PEGASUS_TIMESERIES_FILE_003`` history members."""

from __future__ import annotations

import codecs
import math
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from itertools import islice

from app.core.ambr.refusal import AmbrRefusal
from app.models.domain import ValueCondition

HISTORY_SIGNATURE = "PEGASUS_TIMESERIES_FILE_003"
HEADER_LINES = 3
MAX_LINE_BYTES = 4096

_TIMESTAMP = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})\.(\d{6})(\d)$", re.ASCII
)
_INTERVAL_BOUND = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2})(?:\.(\d{1,7}))?)?$", re.ASCII
)
_FINITE_NUMBER = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$", re.ASCII)
_NON_FINITE = {
    "NaN": ValueCondition.NAN,
    "Infinity": ValueCondition.POS_INF,
    "-Infinity": ValueCondition.NEG_INF,
    "": ValueCondition.BLANK,
}


@dataclass(frozen=True)
class HistoryHeader:
    """The station and channel a history member names in its first three lines."""

    object_key: str
    variable_key: str


@dataclass(frozen=True)
class HistoryRecord:
    """One data line of a history member.

    Attributes:
        ordinal: 0-based position counted from the member's first data line.
        time_token: The timestamp text as written.
        value_token: The value text as written.
        annotation: The third field, when the line has one.
    """

    ordinal: int
    time_token: str
    value_token: str
    annotation: str | None


@dataclass(frozen=True, order=True)
class LocalTick:
    """A naive wall time at 100 ns resolution, ordered exactly.

    Attributes:
        floor: The wall time floored to the microsecond.
        seventh_digit: The tenth-of-a-microsecond digit dropped by the floor.
    """

    floor: datetime
    seventh_digit: int

    def canonical(self) -> str:
        """Return the seven-digit text form used in interpretation options."""
        return self.floor.strftime("%Y-%m-%dT%H:%M:%S.%f") + str(self.seventh_digit)


def _lines(data: bytes, member: str) -> Iterator[str]:
    position = len(codecs.BOM_UTF8) if data.startswith(codecs.BOM_UTF8) else 0
    number = 0
    while position < len(data):
        newline = data.find(b"\n", position)
        stop = len(data) if newline == -1 else newline
        number += 1
        if stop - position > MAX_LINE_BYTES + 1:
            raise _line_too_long(member, number)
        raw = data[position:stop].removesuffix(b"\r")
        if len(raw) > MAX_LINE_BYTES:
            raise _line_too_long(member, number)
        try:
            line = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise AmbrRefusal(
                "ambr_history_invalid",
                f"History member {member!r} is not UTF-8 text",
                {"member": member, "offset": position + exc.start},
            ) from exc
        yield line
        position = stop + 1


def _line_too_long(member: str, number: int) -> AmbrRefusal:
    return AmbrRefusal(
        "ambr_record_invalid",
        f"History member {member!r} line {number} is longer than {MAX_LINE_BYTES} bytes",
        {"member": member, "line_number": number, "limit": MAX_LINE_BYTES},
    )


def _header_from_lines(lines: list[str], member: str) -> HistoryHeader:
    def refuse(message: str) -> AmbrRefusal:
        return AmbrRefusal(
            "ambr_history_format_unsupported",
            f"History member {member!r} {message}",
            {"member": member, "header": [line[:200] for line in lines[:HEADER_LINES]]},
        )

    if not lines or lines[0] != HISTORY_SIGNATURE:
        raise refuse(f"does not start with {HISTORY_SIGNATURE!r}")
    if len(lines) < HEADER_LINES:
        raise refuse("has fewer than three header lines")
    label, separator, object_key = lines[1].partition(",")
    if label != "ObjectKey" or not separator or not object_key:
        raise refuse("has no ObjectKey on line 2")
    label, separator, variable_key = lines[2].partition(",")
    if label != "VariableKey" or not separator or not variable_key:
        raise refuse("has no VariableKey on line 3")
    return HistoryHeader(object_key=object_key, variable_key=variable_key)


def read_header(head: bytes, member: str) -> HistoryHeader:
    """Read the station and channel from the leading bytes of a history member.

    ``head`` holds at least the first three lines; anything after them is ignored.

    Raises:
        AmbrRefusal: ``ambr_history_format_unsupported`` for another framing.
    """
    return _header_from_lines(list(islice(_lines(head, member), HEADER_LINES)), member)


def read_history(data: bytes, member: str) -> tuple[HistoryHeader, Iterator[HistoryRecord]]:
    """Return a member's header and an iterator that decodes its data lines one at a time.

    Raises:
        AmbrRefusal: ``ambr_history_format_unsupported`` for another framing, and, while
            iterating, ``ambr_record_invalid`` for a line without a value field or longer
            than ``MAX_LINE_BYTES``.
    """
    lines = _lines(data, member)
    header = _header_from_lines(list(islice(lines, HEADER_LINES)), member)

    def records() -> Iterator[HistoryRecord]:
        for ordinal, line in enumerate(lines):
            fields = line.split(",", 2)
            if len(fields) < 2:
                raise AmbrRefusal(
                    "ambr_record_invalid",
                    f"History member {member!r} record {ordinal} has no value field",
                    {"member": member, "row_index": ordinal, "line": line[:200]},
                )
            yield HistoryRecord(
                ordinal=ordinal,
                time_token=fields[0],
                value_token=fields[1],
                annotation=fields[2] if len(fields) == 3 else None,
            )

    return header, records()


def parse_tick(token: str) -> LocalTick | None:
    """Parse a ``YYYY-MM-DDTHH:MM:SS.fffffff`` history timestamp, or None if malformed."""
    match = _TIMESTAMP.fullmatch(token)
    if match is None:
        return None
    year, month, day, hour, minute, second, micro, seventh = match.groups()
    try:
        floor = datetime(
            int(year), int(month), int(day), int(hour), int(minute), int(second), int(micro)
        )
    except ValueError:
        return None
    return LocalTick(floor=floor, seventh_digit=int(seventh))


def parse_interval_bound(text: str) -> LocalTick | None:
    """Parse an interval bound with up to seven fractional digits, or None if malformed."""
    match = _INTERVAL_BOUND.fullmatch(text)
    if match is None:
        return None
    year, month, day, hour, minute, second, fraction = match.groups()
    digits = (fraction or "").ljust(7, "0")
    try:
        floor = datetime(
            int(year),
            int(month),
            int(day),
            int(hour),
            int(minute),
            int(second or 0),
            int(digits[:6]),
        )
    except ValueError:
        return None
    return LocalTick(floor=floor, seventh_digit=int(digits[6]))


def classify_value(token: str) -> tuple[ValueCondition, float | None] | None:
    """Return a value token's condition and finite number, or None if it is neither.

    ``NaN``, ``Infinity``, ``-Infinity`` and the empty token are non-finite conditions
    with no number. Any other token must be a plain decimal that parses finite.
    """
    condition = _NON_FINITE.get(token)
    if condition is not None:
        return condition, None
    if _FINITE_NUMBER.fullmatch(token) is None:
        return None
    number = float(token)
    if not math.isfinite(number):
        return None
    return ValueCondition.FINITE, number
