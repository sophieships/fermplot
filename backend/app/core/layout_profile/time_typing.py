"""Typing a column's times: the grammar encodings that read every cell, and what stays open."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from itertools import islice
from typing import Any, Literal

from app.core.layout_profile.cells import TIMESTAMP_PATTERNS, CellRejected, read_time, read_value
from app.core.layout_profile.columns import (
    Elapsed,
    ElapsedHms,
    TimeEncoding,
    Timestamp,
    TimestampFormat,
)
from app.core.layout_profile.draft_rows import Filled
from app.core.layout_profile.numbers import ungroup
from app.core.layout_profile.proposal import Cell, Option, Question, QuestionKind
from app.core.layout_profile.sniff import TIMEISH
from app.core.layout_profile.units import UNIT_LABELS, header_unit, time_unit

Cells = list[tuple[int, str]] | Filled
EVIDENCE_CELLS = 3
UNREAD_OTHER = {"role": "unread", "reason": "other"}
_TIME_NAME = re.compile(
    r"(?<![a-z])(?:time|zeit|elapsed|duration|dauer|age|hours?|timepoint|stunden?)(?![a-z])",
    re.IGNORECASE,
)
_STAMP_NAME = re.compile(r"stamp|date|datum|clock|uhrzeit", re.IGNORECASE)
_HMS = re.compile(r"(\d{1,7}):([0-5]\d):([0-5]\d)(?:\.\d+)?", re.ASCII)
_ORDER_LABELS: dict[TimestampFormat, tuple[str, str]] = {
    "dd.mm.yyyy hh:mm:ss": ("dd.mm.yyyy", "mm.dd.yyyy"),
    "mm/dd/yyyy hh:mm:ss am/pm": ("dd/mm/yyyy", "mm/dd/yyyy"),
    "mm/dd/yyyy hh:mm": ("dd/mm/yyyy", "mm/dd/yyyy"),
}
_FORMATS: tuple[TimestampFormat, ...] = ("iso8601", *_ORDER_LABELS)
_LOCAL_ORDERS = (
    Timestamp(kind="timestamp", format="day_first"),
    Timestamp(kind="timestamp", format="month_first"),
)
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


def _fits(encoding: TimeEncoding, cells: Cells, decimal: str) -> int:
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


def decisive_date_order(cell: tuple[int, str]) -> Literal["day_first", "month_first"] | None:
    """Return an order only when just one calendar reading is possible."""
    left, right = (_fits(choice, [cell], ".") for choice in _LOCAL_ORDERS)
    if left == right:
        return None
    return "day_first" if left else "month_first"


def _swapped_fits(form: TimestampFormat, cells: Cells) -> bool:
    for _, text in cells:
        match = TIMESTAMP_PATTERNS[form].fullmatch(text)
        assert match is not None
        try:
            date(int(match["year"]), int(match["day"]), int(match["month"]))
        except ValueError:
            return False
    return True


def _date_order(form: TimestampFormat, shown: _Shown) -> TimeTyping:
    written = Timestamp(kind="timestamp", format=form)
    day_label, month_label = _ORDER_LABELS[form]
    day_first = form.startswith("dd")
    day = Choice("day_first", f"Day first ({day_label})", time_role(written) if day_first else None)
    month = Choice(
        "month_first", f"Month first ({month_label})", None if day_first else time_role(written)
    )
    return TimeTyping(None, "date_order", (day, month), shown, written)


def _encodings(cells: Cells, decimal: str, shown: _Shown) -> TimeTyping:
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
    choices.append(Choice("other", "A time grammar 1 does not read", None, 0))
    return TimeTyping(None, "time_encoding", tuple(choices), shown)


def _elapsed(
    header: str, unit_cell: str | None, cells: Cells, decimal: str, shown: _Shown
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


def _hms(past_day: bool, shown: _Shown) -> TimeTyping:
    encoding = ElapsedHms(kind="elapsed_hms")
    if past_day:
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
    cells: Cells,
    decimal: str,
    unit_cell: str | None,
) -> TimeTyping | None:
    """Return what a column's non-missing cells say about its times, or None if not times.

    Args:
        position: The column's header position.
        header: Its header text.
        cells: Its non-missing cells, trimmed, with their zero-based lines.
        decimal: The file's decimal separator.
        unit_cell: Its units-row cell, when the file has a units row.
    """
    if not cells:
        return None
    shown = tuple(Cell(index + 1, position, text) for index, text in islice(cells, EVIDENCE_CELLS))
    first = [next(iter(cells))]
    for form in _FORMATS:
        encoding = Timestamp(kind="timestamp", format=form)
        if _fits(encoding, first, decimal) and _fits(encoding, cells, decimal) == len(cells):
            if form != "iso8601" and _swapped_fits(form, cells):
                return _date_order(form, shown)
            return TimeTyping(encoding, evidence=shown)
    past_day = False
    for _, text in cells:
        match = _HMS.fullmatch(text)
        if not match:
            break
        past_day |= int(match[1]) >= 24
    else:
        return _hms(past_day, shown)
    named = _TIME_NAME.search(header) is not None
    stamped = _STAMP_NAME.search(header) is not None
    if all(is_number(text, decimal) for _, text in cells):
        if named and not stamped:
            return _elapsed(header, unit_cell, cells, decimal, shown)
        return _encodings(cells, decimal, shown) if stamped else None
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
