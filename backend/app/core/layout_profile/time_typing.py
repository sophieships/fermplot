"""Typing a column's times: the grammar encodings that read every cell, and what stays open."""

from __future__ import annotations

import re
from array import array
from dataclasses import dataclass
from itertools import islice
from typing import Any, Literal

from app.core.layout_profile.cells import (
    TIMESTAMP_PATTERNS,
    CellRejected,
    join_clock,
    read_time,
    read_value,
    trailing_unit,
)
from app.core.layout_profile.column_names import INSTRUMENT
from app.core.layout_profile.columns import (
    Elapsed,
    ElapsedHms,
    TimeEncoding,
    Timestamp,
    TimestampFormat,
)
from app.core.layout_profile.draft_rows import Filled, PackedColumn
from app.core.layout_profile.numbers import ungroup
from app.core.layout_profile.proposal import Cell, Option, Question, QuestionKind
from app.core.layout_profile.refusal import LAYOUT_NOT_TABULAR, LayoutRefusal
from app.core.layout_profile.sections import STAMP_NAME, TIME_NAME, TIMEISH
from app.core.layout_profile.sniff import Sheet
from app.core.layout_profile.units import UNIT_LABELS, header_unit, time_unit, without_measured_unit

EVIDENCE_CELLS = 3
UNREAD_OTHER = {"role": "unread", "reason": "other"}
_HMS = re.compile(r"(\d{1,7}):[0-5]\d(?::[0-5]\d(?:\.\d+)?)?", re.ASCII)
_FORMATS: tuple[TimestampFormat, ...] = ("iso8601", *TIMESTAMP_PATTERNS)
_DATE = re.compile(r"\d{1,4}[-./]\d{1,2}[-./]\d{2,4}(?:T00:00:00)?")
_CLOCK = re.compile(r"\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)? *(?:[ap]m)?", re.I)
_LOCAL_ORDERS = (
    Timestamp(kind="timestamp", format="day_first"),
    Timestamp(kind="timestamp", format="month_first"),
)
type Cells = list[tuple[int, str]] | Filled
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


def paired_values(sheet: Sheet, day: int, clock: int) -> Filled:
    indices: array[int] = array("I")
    column = PackedColumn(None)
    for index, row in sheet.all_rows():
        if row[day].strip() and row[clock].strip():
            indices.append(index)
            column.append(join_clock(row[day], row[clock]))
    return Filled(indices, column)


def paired_clocks(sheet: Sheet) -> dict[int, int]:
    """Match separate date and time columns only when their labels and values agree."""
    dates = [
        p
        for p, name in enumerate(sheet.header)
        if re.fullmatch("date|datum|dato|fecha", name, re.I)
    ]
    times = [
        p
        for p, name in enumerate(sheet.header)
        if re.fullmatch(
            r"(?:time|clock|uhrzeit|zeit|heure|hora|tid|klokkeslæt)(?:[ _]+(?:UTC|GMT))?",
            name,
            re.I,
        )
    ]
    if len(dates) != 1 or len(times) != 1:
        return {}
    day, clock = dates[0], times[0]
    if any(
        _DATE.fullmatch(row[day].strip()) and _CLOCK.fullmatch(row[clock].strip())
        for _, row in sheet.all_rows()
    ):
        return {day: clock}
    return {}


def decisive_date_order(cell: tuple[int, str]) -> Literal["day_first", "month_first"] | None:
    """Return an order only when just one calendar reading is possible."""
    left, right = (_fits(choice, [cell], ".") for choice in _LOCAL_ORDERS)
    if left == right:
        return None
    return "day_first" if left else "month_first"


def _dates(
    cells: Cells,
    decimal: str,
    shown: _Shown,
    clock: int | None,
) -> TimeTyping | None:
    def stamp(form: TimestampFormat) -> Timestamp:
        return Timestamp(kind="timestamp", format=form, clock_column=clock)

    def fits(form: TimestampFormat) -> int:
        return _fits(stamp(form), cells, decimal)

    if fits("iso8601") * 2 > len(cells):
        return TimeTyping(stamp("iso8601"), evidence=shown)
    formats: tuple[TimestampFormat, ...] = ("day_first", "month_first", "year_first")
    counts = {order: fits(order) for order in formats}
    best = max(counts.values())
    if best * 2 <= len(cells):
        return None
    if counts["day_first"] and counts["month_first"]:
        decisive = {order for cell in cells if (order := decisive_date_order(cell)) is not None}
        if len(decisive) > 1:
            return _encodings(cells, decimal, shown)
    possible: list[TimestampFormat] = [order for order, n in counts.items() if n == best]
    if possible == ["day_first", "month_first"] and all(
        re.match(r"^0?(\d{1,2})[./-]0?\1[./-]", text) for _, text in cells
    ):
        possible = ["day_first"]
    orders = {order: stamp(order) for order in possible}
    legacy: tuple[tuple[TimestampFormat, TimestampFormat], ...] = (
        ("dd.mm.yyyy hh:mm:ss", "day_first"),
        ("mm/dd/yyyy hh:mm", "month_first"),
        ("mm/dd/yyyy hh:mm:ss am/pm", "month_first"),
    )
    for explicit, order in legacy:
        if order in orders and fits(explicit) == len(cells):
            orders[order] = stamp(explicit)
    first = orders[possible[0]]
    if len(possible) == 1:
        return TimeTyping(first, evidence=shown)
    choices = tuple(
        Choice(order, order.replace("_", " ").capitalize(), time_role(time))
        for order, time in orders.items()
    )
    return TimeTyping(None, "date_order", choices, shown, first)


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
    choices.append(Choice("other", "Other time format", None, 0))
    return TimeTyping(None, "time_encoding", tuple(choices), shown)


def _elapsed(
    header: str, unit_cell: str | None, cells: Cells, decimal: str, shown: _Shown
) -> TimeTyping:
    stated = (header_unit(header), None if unit_cell is None else time_unit(unit_cell))
    named = {unit for unit in stated if unit is not None}
    if len(named) == 1:
        encoding = Elapsed(kind="elapsed", unit=named.pop())
        if _fits(encoding, cells, decimal) * 2 <= len(cells):
            return _encodings(cells, decimal, shown)
        return TimeTyping(encoding, evidence=shown)
    choices = tuple(
        Choice(unit, label, time_role(Elapsed(kind="elapsed", unit=unit)))
        for unit, label in UNIT_LABELS.items()
    )
    return TimeTyping(None, "elapsed_unit", choices, shown, Elapsed(kind="elapsed", unit="h"))


def elapsed_parts(text: str) -> int:
    """Zero in a two-part cell carries no evidence about the scale."""
    text = text.strip()
    if _HMS.fullmatch(text) is None or text.count(":") == 1 and not text.strip("0:"):
        return 0
    return text.count(":") + 1


def _hms(header: str, cells: Cells, shown: _Shown) -> TimeTyping:
    encoding = ElapsedHms(kind="elapsed_hms")
    two = all(t.count(":") == 1 for _, t in cells)
    if two or any(elapsed_parts(t) == 2 for _, t in cells):
        minutes = ElapsedHms(kind="elapsed_hms", minutes_first=True)
        if two and (re.search(r"\bm{1,2}:ss\b", header, re.I) or header_unit(header) == "min"):
            return TimeTyping(minutes, evidence=shown)
        if two and (re.search(r"\bh{1,2}:mm\b", header, re.I) or header_unit(header) == "h"):
            return TimeTyping(encoding, evidence=shown)
        if not two:
            encoding = ElapsedHms(kind="elapsed_hms", minutes_first=False)
        choices = (
            Choice("elapsed_hms", "Hours and minutes", time_role(encoding)),
            Choice("elapsed_ms", "Minutes and seconds", time_role(minutes)),
        )
        return TimeTyping(None, "time_encoding", choices, shown, encoding)
    if re.search(
        r"(?<![a-z])(?:elapsed|duration|laufzeit|prozesszeit|run time|process time)(?![a-z])",
        header,
        re.I,
    ) or any(int(text.split(":")[0]) >= 24 for _, text in cells):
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
    if not cells or INSTRUMENT.search(header):
        return None
    shown = tuple(Cell(index + 1, position, text) for index, text in islice(cells, EVIDENCE_CELLS))
    if any(re.match(r"\d{1,4}[./-]\d{1,2}[./-]", t) for _, t in cells):
        dates = _dates(cells, decimal, shown, clock)
        if dates is not None:
            return dates
        if clock is not None:
            raise LayoutRefusal(
                LAYOUT_NOT_TABULAR,
                "Check the date order and dates beside the clock.",
                {"column_position": position},
            )
    matched = sum(_HMS.fullmatch(t) is not None for _, t in cells)
    if matched == len(cells):
        return _hms(header, cells, shown)
    title = without_measured_unit(header)
    unit = trailing_unit(header) or unit_cell
    if (
        unit is not None
        and unit.strip()
        and time_unit(unit) is None
        and re.search(r"[%°/]|^(?:[µmk]?g|[µm]?l|rpm|vvm|mbar|bar|kpa|mv|ph)$", unit, re.I)
    ):
        return None
    named = TIME_NAME.search(title) is not None or (
        header_unit(header) is not None
        and re.match(r"^(?:culture|run|process|fermentation)\b", header, re.I) is not None
    )
    if (
        unit_cell is not None
        and time_unit(unit_cell) is not None
        and title.casefold().endswith(("time", "zeit", "tid"))
    ):
        named = True
    stamped = STAMP_NAME.search(title) is not None
    numbers = sum(is_number(text, decimal) for _, text in cells)
    if header.casefold() == "tag" and not numbers:
        return None
    if numbers == len(cells):
        if not named and not stamped and position == 0 and header_unit(header) in {"h", "d", "min"}:
            readings = (read_value(ungroup(t, decimal), decimal) for _, t in cells)
            first = previous = next(readings)
            for reading in readings:
                if reading < previous:
                    break
                previous = reading
            else:
                named = previous > first
        if named or stamped:
            second = Timestamp(kind="timestamp", format="unix_s")
            millisecond = Timestamp(kind="timestamp", format="unix_ms")
            for clock_time in (second, millisecond):
                if _fits(clock_time, list(islice(cells, 1)), decimal) and _fits(
                    clock_time, cells, decimal
                ) == len(cells):
                    return TimeTyping(clock_time, evidence=shown)
            elapsed = _elapsed(header, unit_cell, cells, decimal, shown)
            if stamped and all(
                36526 <= read_value(ungroup(t, decimal), decimal) < 100000 for _, t in cells
            ):
                excel = Timestamp(kind="timestamp", format="excel_1900")
                choices = (
                    Choice("excel_1900", "Excel date number", time_role(excel)),
                    *elapsed.choices,
                )
                if elapsed.time is not None:
                    choices += (Choice("elapsed", "Elapsed time", time_role(elapsed.time)),)
                return TimeTyping(None, "time_encoding", choices, shown, excel)
            return elapsed
        return None
    if named and not stamped and 2 * numbers > len(cells) and not matched:
        return _elapsed(header, unit_cell, cells, decimal, shown)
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
            if (
                option_id == "unread"
                and len(typings) == 1
                and any(c.id == "elapsed_hms" and c.column is not None for _, c in choices)
            ):
                continue
            same = [(p, choice) for p, choice in choices if choice.id == option_id]
            sets = {f"columns.{p}": c.column for p, c in same if c.column is not None}
            counts = [c.explains for _, c in same if c.explains is not None]
            explains = sum(counts) if counts else None
            options.append(Option(option_id, same[0][1].label, sets, explains))
        evidence = tuple(cell for typing in group.values() for cell in typing.evidence)
        questions.append(Question("", kind, tuple(group), tuple(options), evidence, True))

    return questions
