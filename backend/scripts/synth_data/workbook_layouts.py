"""Workbook layout writers: generated runs written as the workbooks engineers keep.

Each writer lays a run's series groups side by side on a sheet, each its time column and
its metrics, as the tidy CSV does. The writers differ in what surrounds that table and
how its times are stored.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from app.core.layout_profile.columns import (
    Column,
    Elapsed,
    ElapsedHms,
    TimeColumn,
    TimeEncoding,
    Timestamp,
    UnreadColumn,
    ValueColumn,
)
from app.core.layout_profile.grammar import WorkbookContainer
from scripts.synth_data.answer_key import Answer, answer_profile
from scripts.synth_data.run_table import Clock, RunTable, split_unit
from scripts.synth_data.xlsx_writer import (
    Formula,
    Value,
    Worksheet,
    column_letters,
    serial,
    workbook,
)

Times = Literal["hours", "dates", "durations", "formula"]
SHEET = "Data"
README = "Readme"
_GROUP = "Readings ({unit})"
_SEPARATOR = " / "
_HOURS = Elapsed(kind="elapsed", unit="h")
_Range = tuple[int, int, int, int]
_ENCODINGS: dict[Times, TimeEncoding] = {
    "hours": _HOURS,
    "dates": Timestamp(kind="timestamp", format="iso8601"),
    "durations": ElapsedHms(kind="elapsed_hms"),
    "formula": _HOURS,
}
_HEADERS: dict[Times, str] = {
    "hours": "Time (h)",
    "dates": "Date and time",
    "durations": "Elapsed",
    "formula": "Time (h)",
}


@dataclass(frozen=True)
class _Column:
    """One column of the table: its header cells, its role and a cell for every data row.

    Attributes:
        group: The upper header row's text, or the whole header where ``name`` is empty.
        name: The lower header row's text.
        role: The column's role in the answer profile.
        cells: The column's cells, one per data row.
    """

    group: str
    name: str
    role: Column
    cells: tuple[Value, ...]

    @property
    def header(self) -> str:
        """Return the header text the reader makes of the two cells."""
        return f"{self.group}{_SEPARATOR}{self.name}" if self.name else self.group


@dataclass(frozen=True)
class WorkbookLayout:
    """A wide layout written on a sheet of an xlsx workbook.

    Attributes:
        times: How each series group's time is stored: elapsed hours, typed dates and
            times, typed durations, or a formula of the hours from the run's start to a
            typed timestamp.
        title: Whether a merged title and the run's details stand above the header.
        grouped: Whether a second header row names each metric under a group label that
            carries its unit, merged over the metrics of one unit.
        sheet_per_run: Whether each run of the file is a sheet of its own after a readme.
        date1904: Whether the workbook counts its dates from 1904.
        zone: The zone in whose wall time typed dates and timestamps are written.
    """

    times: Times = "hours"
    title: bool = False
    grouped: bool = False
    sheet_per_run: bool = False
    date1904: bool = False
    zone: str = "UTC"

    def _wall(self, run: RunTable, hours: float) -> datetime:
        return run.instant(hours).astimezone(ZoneInfo(self.zone)).replace(tzinfo=None)

    def _metric(self, metric: str) -> tuple[str, str]:
        name, unit = split_unit(metric)
        if not self.grouped or unit is None:
            return metric, ""
        return _GROUP.format(unit=unit), name

    def _clock(self, run: RunTable, clock: Clock, left: int, first: int) -> list[_Column]:
        rows = max(len(c.times) for c in run.clocks)
        pad: tuple[Value, ...] = (None,) * (rows - len(clock.times))
        columns = []
        if self.times == "formula":
            stamps = tuple(self._wall(run, hours) for hours in clock.times)
            unread = UnreadColumn(role="unread", reason="other")
            columns.append(_Column("Timestamp", "", unread, stamps + pad))
            stamp = column_letters(left)
            zero = serial(self._wall(run, 0.0), date1904=self.date1904)
            cells: tuple[Value, ...] = tuple(
                Formula(f"({stamp}{first + i}-{zero!r})*24", hours)
                for i, hours in enumerate(clock.times)
            )
        elif self.times == "dates":
            cells = tuple(self._wall(run, hours) for hours in clock.times)
        elif self.times == "durations":
            cells = tuple(timedelta(hours=hours) for hours in clock.times)
        else:
            cells = clock.times
        time = TimeColumn(role="time", time=_ENCODINGS[self.times])
        columns.append(_Column(_HEADERS[self.times], "", time, cells + pad))
        value = ValueColumn(role="value", time_column=left + len(columns) - 1)
        for index, metric in enumerate(clock.metrics):
            group, name = self._metric(metric)
            readings = tuple(row[index] for row in clock.rows) + pad
            columns.append(_Column(group, name, value, readings))
        return columns

    def _title(self, run: RunTable) -> list[list[Value]]:
        if not self.title:
            return []
        return [
            ["Batch report"],
            [],
            ["Batch", run.name],
            ["Started", self._wall(run, 0.0)],
            [],
            [],
        ]

    def _columns(self, run: RunTable) -> list[_Column]:
        first = len(self._title(run)) + (2 if self.grouped else 1) + 1
        columns: list[_Column] = []
        for clock in run.clocks:
            columns.extend(self._clock(run, clock, len(columns), first))
        return columns

    def _header(
        self, columns: Sequence[_Column], top: int
    ) -> tuple[list[list[Value]], list[_Range]]:
        if not self.grouped:
            return [[column.header for column in columns]], []
        groups: list[Value] = []
        merges: list[_Range] = []
        spans: list[list[int]] = []
        for position, column in enumerate(columns):
            before = columns[position - 1] if position else None
            if column.name and before is not None and before.name and before.group == column.group:
                spans[-1][1] = position
                groups.append(None)
                continue
            groups.append(column.group)
            if column.name:
                spans.append([position, position])
            else:
                merges.append((top, position, top + 1, position))
        merges.extend((top, left, top, right) for left, right in spans if right > left)
        return [groups, [column.name or None for column in columns]], merges

    def sheet(self, run: RunTable, name: str) -> Worksheet:
        """Return the sheet one run is written on."""
        columns = self._columns(run)
        rows = self._title(run)
        merges: list[_Range] = [(0, 0, 0, 3)] if self.title else []
        header, spans = self._header(columns, len(rows))
        rows.extend(header)
        rows.extend(list(row) for row in zip(*(column.cells for column in columns), strict=True))
        return Worksheet(name, rows, [*merges, *spans])

    def write(self, runs: Sequence[RunTable]) -> bytes:
        """Return the workbook holding the runs: one sheet, or one per run after a readme."""
        if not self.sheet_per_run:
            (run,) = runs
            return workbook([self.sheet(run, SHEET)], date1904=self.date1904)
        readme = Worksheet(README, [["Runs, one sheet each"], *([run.name] for run in runs)])
        sheets = [self.sheet(run, run.name) for run in runs]
        return workbook([readme, *sheets], date1904=self.date1904)

    def answer(self, run: RunTable) -> Answer:
        """Return the profile that reads one run of the workbook."""
        columns = self._columns(run)
        container = WorkbookContainer(
            kind="workbook",
            sheet=run.name if self.sheet_per_run else SHEET,
            header_rows=2 if self.grouped else 1,
        )
        profile = answer_profile(
            container, [column.header for column in columns], [column.role for column in columns]
        )
        return Answer(run, profile, self.zone if self.times == "dates" else None)


TITLE_BLOCK = WorkbookLayout(title=True)
MERGED_HEADER = WorkbookLayout(grouped=True)
TYPED_DATES = WorkbookLayout(times="dates", date1904=True, zone="Europe/Berlin")
TYPED_DURATIONS = WorkbookLayout(times="durations")
SHEETS = WorkbookLayout(sheet_per_run=True)
FORMULAS = WorkbookLayout(times="formula")
