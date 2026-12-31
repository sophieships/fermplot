"""Typing a column's times: the grammar encodings that read every cell, and what stays open."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from app.core.layout_profile.cells import (
    TIMESTAMP_PATTERNS,
    CellRejected,
    read_time,
    read_value,
)
from app.core.layout_profile.columns import (
    Elapsed,
    ElapsedHms,
    TimeEncoding,
    Timestamp,
    TimestampFormat,
)
from app.core.layout_profile.numbers import ungroup
from app.core.layout_profile.proposal import Cell, Option, Question, QuestionKind
from app.core.layout_profile.sniff import TIMEISH, Sheet
from app.core.layout_profile.units import UNIT_LABELS, header_unit, time_unit

EVIDENCE_CELLS = 3
UNREAD_OTHER = {"role": "unread", "reason": "other"}
_TIME_NAME = re.compile(
    r"(?<![a-z])(?:time|elapsed|duration|age|hours?|days?|timepoint|temps|durée|"
    r"zeit|prozesszeit|laufzeit|versuchszeit|dauer|stunden?|tid|procestid|forløbet)(?![a-z])",
    re.IGNORECASE,
)
_STAMP_NAME = re.compile(r"stamp|date|datum|clock|uhrzeit", re.IGNORECASE)
_HMS = re.compile(r"(\d{1,7}):[0-5]\d(?::[0-5]\d(?:\.\d+)?)?", re.ASCII)
_FORMATS: tuple[TimestampFormat, ...] = ("iso8601", *TIMESTAMP_PATTERNS)
_DATE = re.compile(r"\d{1,4}[-./]\d{1,2}[-./]\d{2,4}(?:T00:00:00)?")
_CLOCK = re.compile(r"\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)? *(?:[ap]m)?", re.I)
_Shown = tuple[Cell, ...]


@dataclass(frozen=True)
class Choice:
    """One reading a time question offers for a column.

    Attributes:
        id: The option id it becomes.
        label: The reading as a person reads it.
        column: The column role it gives, or None when grammar 1 has no such encoding.
        explains: How many of the column's cells the reading fits.
    """

    id: str
    label: str
    column: dict[str, Any] | None
    explains: int | None = None


@dataclass(frozen=True)
class TimeTyping:
    """What a column's cells say about its times.

    Attributes:
        time: The encoding that reads every cell, when the cells settle it.
        ask: The question kind, when they do not.
        choices: The readings that question offers.
        evidence: The cells behind the encoding or the question.
        order: The encoding that orders the column's clock while it is open, if one
            reads every cell.
    """

    time: TimeEncoding | None
    ask: QuestionKind | None = None
    choices: tuple[Choice, ...] = ()
    evidence: tuple[Cell, ...] = ()
    order: TimeEncoding | None = None

    @property
    def clock(self) -> TimeEncoding | None:
        """Return the encoding the column's clock is read in, settled or provisional."""
        return self.time or self.order


def time_role(encoding: TimeEncoding) -> dict[str, Any]:
    """Return the JSON column role of a time column in ``encoding``."""
    return {"role": "time", "time": encoding.model_dump(mode="json")}


def is_number(text: str, decimal: str) -> bool:
    """Return whether a non-missing cell reads as a finite number under ``decimal``."""
    try:
        read_value(ungroup(text, decimal), decimal)
    except CellRejected:
        return False
    return True


def _fits(encoding: TimeEncoding, cells: list[tuple[int, str]], decimal: str) -> int:
    fitting = 0
    for index, text in cells:
        try:
            read_time(
                encoding, text, decimal=decimal, zone="UTC", row_number=index + 1, column_name=""
            )
        except CellRejected:
            continue
        fitting += 1
    return fitting


def paired_clocks(sheet: Sheet) -> dict[int, int]:
    """Match separate date and time columns only when their labels and values agree."""
    dates = [p for p, name in enumerate(sheet.header) if re.fullmatch("date|datum", name, re.I)]
    times = [
        p
        for p, name in enumerate(sheet.header)
        if re.fullmatch(
            r"(?:time|clock|uhrzeit|heure|tid|klokkeslæt)(?:[ _]+(?:UTC|GMT))?", name, re.I
        )
    ]
    if len(dates) != 1 or len(times) != 1:
        return {}
    day, clock = dates[0], times[0]
    if any(
        _DATE.fullmatch(row[day].strip()) and _CLOCK.fullmatch(row[clock].strip())
        for _, row in sheet.rows
    ):
        return {day: clock}
    return {}


def _dates(
    cells: list[tuple[int, str]],
    decimal: str,
    shown: _Shown,
    clock: int | None,
) -> TimeTyping | None:
    def stamp(form: TimestampFormat) -> Timestamp:
        return Timestamp(kind="timestamp", format=form, clock_column=clock)

    def fits(form: TimestampFormat) -> int:
        return _fits(stamp(form), cells, decimal)

    for form in ("iso8601", "year_first"):
        if fits(form) * 2 > len(cells):
            return TimeTyping(stamp(form), evidence=shown)
    day, month = stamp("day_first"), stamp("month_first")
    day_count, month_count = fits("day_first"), fits("month_first")
    if 2 * max(day_count, month_count) <= len(cells):
        return None
    if day_count and month_count:
        # A single decisive date suffices, but contradictory evidence cannot settle an order.
        decisive = set()
        for cell in cells:
            left, right = (_fits(choice, [cell], decimal) for choice in (day, month))
            if left != right:
                decisive.add(left > right)
        if len(decisive) > 1:
            return _encodings(cells, decimal, shown)
    if day_count and fits("dd.mm.yyyy hh:mm:ss") == len(cells):
        day = stamp("dd.mm.yyyy hh:mm:ss")
    if month_count:
        for form in ("mm/dd/yyyy hh:mm", "mm/dd/yyyy hh:mm:ss am/pm"):
            if fits(form) == len(cells):
                month = stamp(form)
                break
    if day_count == month_count:
        # Reversing a date such as 01/01/2000 cannot change its meaning.
        if all(re.match(r"^0?(\d{1,2})[./-]0?\1[./-]", text) for _, text in cells):
            return TimeTyping(day, evidence=shown)
        choices = (
            Choice("day_first", "Day first", time_role(day)),
            Choice("month_first", "Month first", time_role(month)),
        )
        return TimeTyping(None, "date_order", choices, shown, day)
    return TimeTyping(day if day_count > month_count else month, evidence=shown)


def _encodings(cells: list[tuple[int, str]], decimal: str, shown: _Shown) -> TimeTyping:
    choices = [Choice("unread", "Not a time column", UNREAD_OTHER)]
    counts = {
        "elapsed_hms": ("h:mm:ss", sum(_HMS.fullmatch(text) is not None for _, text in cells)),
        "number": ("A number", sum(is_number(text, decimal) for _, text in cells)),
    }
    for form in _FORMATS:
        fitting = _fits(Timestamp(kind="timestamp", format=form), cells, decimal)
        counts[form] = (f"Timestamp {form}", fitting)
    for key, (label, fitting) in counts.items():
        if fitting:
            choices.append(Choice(key, label, None, fitting))
    choices.append(Choice("other", "Other time format", None, 0))
    return TimeTyping(None, "time_encoding", tuple(choices), shown)


def _elapsed(
    header: str, unit_cell: str | None, cells: list[tuple[int, str]], decimal: str, shown: _Shown
) -> TimeTyping:
    stated = (header_unit(header), None if unit_cell is None else time_unit(unit_cell))
    named = {unit for unit in stated if unit is not None}
    if len(named) == 1:
        encoding = Elapsed(kind="elapsed", unit=named.pop())
        if _fits(encoding, cells, decimal) < len(cells):
            return _encodings(cells, decimal, shown)
        return TimeTyping(encoding, evidence=shown)
    choices = tuple(
        Choice(unit, label, time_role(Elapsed(kind="elapsed", unit=unit)))
        for unit, label in UNIT_LABELS.items()
    )
    return TimeTyping(None, "elapsed_unit", choices, shown, Elapsed(kind="elapsed", unit="h"))


def _hms(matches: list[re.Match[str]], shown: _Shown) -> TimeTyping:
    encoding = ElapsedHms(kind="elapsed_hms")
    if any(int(match[1]) >= 24 for match in matches):
        return TimeTyping(encoding, evidence=shown)
    choices = (
        Choice("elapsed_hms", "Elapsed h:mm:ss", time_role(encoding)),
        Choice("time_of_day", "Time of day", None),
        Choice("unread", "Not a time column", UNREAD_OTHER),
    )
    return TimeTyping(None, "time_encoding", choices, shown, encoding)


def type_time(
    position: int,
    header: str,
    cells: list[tuple[int, str]],
    decimal: str,
    unit_cell: str | None,
    clock: int | None = None,
) -> TimeTyping | None:
    """Return what a column's non-missing cells say about its times, or None if not times.

    Args:
        position: The column's header position.
        header: Its header text.
        cells: Its non-missing cells, trimmed, with their zero-based lines.
        decimal: The file's decimal separator.
        unit_cell: Its units-row cell, when the file has a units row.
        clock: Companion time-of-day column paired with this date.
    """
    if not cells:
        return None
    shown = tuple(Cell(index + 1, position, text) for index, text in cells[:EVIDENCE_CELLS])
    if any(re.match(r"\d{1,4}[./-]\d{1,2}[./-]", t) for _, t in cells):
        dates = _dates(cells, decimal, shown, clock)
        if dates is not None:
            return dates
    matches = [_HMS.fullmatch(text) for _, text in cells]
    if all(matches):
        return _hms([match for match in matches if match is not None], shown)
    named = (
        _TIME_NAME.search(header) is not None
        or (
            header_unit(header) is not None
            and re.match(r"^(?:culture|run|process|fermentation)\b", header, re.I) is not None
        )
        or (
            unit_cell is not None
            and time_unit(unit_cell) is not None
            and header.casefold().endswith(("time", "zeit", "tid"))
        )
    )
    stamped = _STAMP_NAME.search(header) is not None
    numbers = [(i, text) for i, text in cells if is_number(text, decimal)]
    if len(numbers) == len(cells):
        if named and not stamped:
            return _elapsed(header, unit_cell, cells, decimal, shown)
        return _encodings(cells, decimal, shown) if stamped else None
    if named and not stamped and 2 * len(numbers) > len(cells) and not any(matches):
        return _elapsed(header, unit_cell, numbers, decimal, shown)
    timeish = sum(TIMEISH.fullmatch(text) is not None for _, text in cells)
    if timeish == len(cells) or (timeish and named):
        return _encodings(cells, decimal, shown)
    return None


_TIME_KINDS: tuple[QuestionKind, ...] = ("time_encoding", "date_order", "elapsed_unit")


def time_questions(typings: dict[int, TimeTyping]) -> list[Question]:
    questions = []
    for kind in _TIME_KINDS:
        group = {p: typing for p, typing in typings.items() if typing.ask == kind}
        if not group:
            continue
        choices = [(p, choice) for p, typing in group.items() for choice in typing.choices]
        options = []
        for option_id in dict.fromkeys(choice.id for _, choice in choices):
            same = [(p, choice) for p, choice in choices if choice.id == option_id]
            sets = {f"columns.{p}": c.column for p, c in same if c.column is not None}
            counts = [c.explains for _, c in same if c.explains is not None]
            explains = sum(counts) if counts else None
            options.append(Option(option_id, same[0][1].label, sets, explains))
        evidence = tuple(cell for typing in group.values() for cell in typing.evidence)
        questions.append(Question("", kind, tuple(group), tuple(options), evidence, True))

    return questions
