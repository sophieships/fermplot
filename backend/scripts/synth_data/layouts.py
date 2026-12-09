"""Layout writers: generated runs rendered as the exports other software writes.

A layout writer is the inverse of a layout profile. ``render`` writes the runs one file
holds; ``answers`` returns, for each of them, the grammar 1 profile that reads it back.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from zoneinfo import ZoneInfo

from app.core.layout_profile.columns import (
    Column,
    Elapsed,
    ElapsedUnit,
    IdentifierColumn,
    SeriesKeyColumn,
    TagColumn,
    TimeColumn,
    TimeEncoding,
    Timestamp,
    UnitColumn,
    ValueColumn,
)
from app.core.layout_profile.grammar import DelimitedContainer, Delimiter, Encoding, Units
from scripts.synth_data import workbook_layouts
from scripts.synth_data.answer_key import Answer, answer_profile
from scripts.synth_data.block_layouts import StackedBlocks
from scripts.synth_data.run_table import CONTROLLED, TEMPERATURE, Clock, RunTable, split_unit
from scripts.synth_data.workbook_layouts import WorkbookLayout

_HOURS_PER_UNIT = {"h": (1, 1), "d": (24, 1), "s": (1, 3600)}
_CODECS = {"utf-8": "utf-8", "utf-16": "utf-16", "cp1252": "cp1252"}
_DELIMITERS = {"comma": ",", "semicolon": ";", "tab": "\t"}
_ACTUATORS = {"pH": "Base Weight (kg)", "DO (%)": "Agitation (RPM)"}
_PATTERNS = {"dd.mm.yyyy hh:mm:ss": "%d.%m.%Y %H:%M:%S", "iso8601": "%Y-%m-%d %H:%M:%S"}


class Layout(StrEnum):
    """A layout a run can be rendered in."""

    TIDY = "tidy"
    EUROPEAN = "european"
    PREAMBLE_UNITS_ROW = "preamble_units_row"
    TAB_UTF16 = "tab_utf16"
    LONG = "long"
    ELAPSED_DAYS = "elapsed_days"
    ELAPSED_SECONDS = "elapsed_seconds"
    VENDOR = "vendor"
    STACKED = "stacked"
    VESSELS_SIDE_BY_SIDE = "vessels_side_by_side"
    VESSEL_BLOCKS = "vessel_blocks"
    WORKBOOK_TITLE_BLOCK = "workbook_title_block"
    WORKBOOK_MERGED_HEADER = "workbook_merged_header"
    WORKBOOK_TYPED_DATES = "workbook_typed_dates"
    WORKBOOK_TYPED_DURATIONS = "workbook_typed_durations"
    WORKBOOK_SHEETS = "workbook_sheets"
    WORKBOOK_FORMULAS = "workbook_formulas"


@dataclass(frozen=True)
class _Channel:
    """One column a writer writes for a metric.

    Attributes:
        label: The column's header text.
        unit: The unit as the file writes it.
        metric: The run's metric whose readings, or whose recorded setpoint, it carries.
        setpoint: Whether it carries the metric's recorded setpoint instead of its readings.
    """

    label: str
    unit: str | None
    metric: str
    setpoint: bool = False


def _in_unit(hours: float, unit: str) -> float:
    multiplier, divisor = _HOURS_PER_UNIT[unit]
    return float(Decimal(repr(hours)) * divisor / multiplier)


def _number(value: float | None, decimal: str = ".") -> str:
    return "" if value is None else repr(value).replace(".", decimal)


def _wall(instant: datetime, zone: str, pattern: str) -> str:
    local = instant.astimezone(ZoneInfo(zone))
    fraction = f".{local.microsecond:06d}" if local.microsecond else ""
    return local.strftime(pattern) + fraction


def _encode(container: DelimitedContainer, rows: list[list[str]]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=_DELIMITERS[container.delimiter], lineterminator="\r\n")
    writer.writerows(rows)
    return buffer.getvalue().encode(_CODECS[container.encoding])


def _bracketed(name: str, unit: str | None, brackets: str = "()") -> str:
    return name if unit is None else f"{name} {brackets[0]}{unit}{brackets[1]}"


@dataclass(frozen=True)
class _SideBySide:
    """A wide layout that writes each clock as its time column followed by its metrics."""

    encoding: Encoding
    delimiter: Delimiter
    time: TimeEncoding
    time_header: Callable[[Clock], str]
    brackets: str = "()"
    units: Units = "in_header"
    decimal: str = "."
    zone: str | None = None
    respell: dict[str, str] = field(default_factory=dict)
    preamble: bool = False
    key: str | None = None

    @property
    def container(self) -> DelimitedContainer:
        """Return the file's encoding and delimiter."""
        return DelimitedContainer(
            kind="delimited", encoding=self.encoding, delimiter=self.delimiter
        )

    def _channel(self, metric: str) -> _Channel:
        name, unit = split_unit(metric)
        written = None if unit is None else self.respell.get(unit, unit)
        if self.units == "row_below_header":
            return _Channel(name, written, metric)
        return _Channel(_bracketed(name, written, self.brackets), written, metric)

    def _time(self, run: RunTable, hours: float) -> str:
        if isinstance(self.time, Elapsed):
            return _number(_in_unit(hours, self.time.unit), self.decimal)
        if not isinstance(self.time, Timestamp):
            raise ValueError(f"Unsupported time encoding: {self.time!r}")
        if self.zone is None:
            raise ValueError("A timestamp layout requires a zone")
        return _wall(run.instant(hours), self.zone, _PATTERNS[self.time.format])

    def _header(self, run: RunTable) -> list[str]:
        header = [] if self.key is None else [self.key]
        for clock in run.clocks:
            header.append(self.time_header(clock))
            header.extend(self._channel(metric).label for metric in clock.metrics)
        return header

    def rows(self, runs: Sequence[RunTable]) -> list[list[str]]:
        """Return the file's rows: preamble, header, units row and every run's readings."""
        first = runs[0]
        signature = [(clock.time_column, clock.metrics) for clock in first.clocks]
        if any([(c.time_column, c.metrics) for c in run.clocks] != signature for run in runs):
            raise ValueError("runs stacked in one file must have the same series groups")
        rows = (
            [["Run", first.name], ["Start", first.start.isoformat()], []] if self.preamble else []
        )
        rows.append(self._header(first))
        if self.units == "row_below_header":
            rows.append([unit for c in first.clocks for unit in ("h", *self._units(c))])
        for run in runs:
            for index in range(max(len(clock.times) for clock in run.clocks)):
                row = [] if self.key is None else [run.name]
                for clock in run.clocks:
                    if index >= len(clock.times):
                        row.extend([""] * (1 + len(clock.metrics)))
                        continue
                    row.append(self._time(run, clock.times[index]))
                    row.extend(_number(value, self.decimal) for value in clock.rows[index])
                rows.append(row)
        return rows

    def _units(self, clock: Clock) -> list[str]:
        return [self._channel(metric).unit or "" for metric in clock.metrics]

    def answer(self, run: RunTable) -> Answer:
        """Return the profile that reads one run of the file."""
        columns: list[Column] = [] if self.key is None else [SeriesKeyColumn(role="series_key")]
        for clock in run.clocks:
            position = len(columns)
            columns.append(TimeColumn(role="time", time=self.time))
            columns.extend(ValueColumn(role="value", time_column=position) for _ in clock.metrics)
        profile = answer_profile(
            self.container,
            self._header(run),
            columns,
            units=self.units,
            decimal=self.decimal,
            select=None if self.key is None else run.name,
        )
        return Answer(run, profile, self.zone)


class _Long:
    """A long table: one row per reading, naming its channel and unit, at a UTC instant."""

    container = DelimitedContainer(kind="delimited", encoding="utf-8", delimiter="comma")
    header = ("Batch", "Timestamp", "Parameter", "Value", "Unit")

    def rows(self, runs: Sequence[RunTable]) -> list[list[str]]:
        """Return the header and one row per reading, in time order."""
        (run,) = runs
        readings = sorted(
            (hours, order, position, metric, value)
            for order, clock in enumerate(run.clocks)
            for position, metric in enumerate(clock.metrics)
            for hours, value in clock.readings(metric)
        )
        rows = [list(self.header)]
        for hours, _, _, metric, value in readings:
            name, unit = split_unit(metric)
            stamp = _wall(run.instant(hours), "UTC", "%Y-%m-%dT%H:%M:%S") + "Z"
            rows.append([run.name, stamp, name, _number(value), unit or ""])
        return rows

    def answer(self, run: RunTable) -> Answer:
        """Return the profile that reads the file."""
        columns = (
            IdentifierColumn(role="identifier"),
            TimeColumn(role="time", time=Timestamp(kind="timestamp", format="iso8601")),
            TagColumn(role="tag"),
            ValueColumn(role="value", time_column=1),
            UnitColumn(role="unit"),
        )
        profile = answer_profile(self.container, self.header, columns, units="none", long=True)
        return Answer(run, profile, None)


class _Vendor:
    """A controller's online export: ``.PV`` readings beside ``.SP`` and ``.Out`` columns.

    A controlled metric's ``.SP`` column carries the setpoint the run recorded, and its
    ``.Out`` column carries the actuator the run records for that loop, so a setpoint or an
    output read as the measurement gives readings the run does not have.
    """

    container = DelimitedContainer(kind="delimited", encoding="utf-8", delimiter="comma")
    zone = "America/Chicago"

    def _channels(self, run: RunTable) -> list[_Channel]:
        clock = run.clock_of(TEMPERATURE)
        actuators = {loop: out for loop, out in _ACTUATORS.items() if out in clock.metrics}
        channels = []
        for metric in clock.metrics:
            if metric in actuators.values():
                continue
            name, unit = split_unit(metric)
            channels.append(_Channel(_bracketed(f"{name}.PV", unit, "[]"), unit, metric))
            if metric in CONTROLLED:
                channels.append(_Channel(_bracketed(f"{name}.SP", unit, "[]"), unit, metric, True))
            if metric in actuators:
                out_unit = split_unit(actuators[metric])[1]
                label = _bracketed(f"{name}.Out", out_unit, "[]")
                channels.append(_Channel(label, out_unit, actuators[metric]))
        return channels

    def rows(self, runs: Sequence[RunTable]) -> list[list[str]]:
        """Return the header and one row per online reading time."""
        (run,) = runs
        clock = run.clock_of(TEMPERATURE)
        channels = self._channels(run)
        rows = [["Timestamp", *(channel.label for channel in channels)]]
        for hours, values in zip(clock.times, clock.rows, strict=True):
            row = [_wall(run.instant(hours), self.zone, "%Y-%m-%d %H:%M:%S")]
            for channel in channels:
                if channel.setpoint:
                    row.append(_number(run.setpoint(channel.metric, hours)))
                else:
                    row.append(_number(values[clock.metrics.index(channel.metric)]))
            rows.append(row)
        return rows

    def answer(self, run: RunTable) -> Answer:
        """Return the profile that reads the file."""
        channels = self._channels(run)
        columns: list[Column] = [
            TimeColumn(role="time", time=Timestamp(kind="timestamp", format="iso8601"))
        ]
        columns.extend(ValueColumn(role="value", time_column=0) for _ in channels)
        find = ["Timestamp", *(channel.label for channel in channels)]
        return Answer(run, answer_profile(self.container, find, columns), self.zone)


class _Vessels:
    """Several runs side by side, each run's name inside every column name of its vessel.

    Each vessel writes each of its series groups as a time column of its own followed by
    the group's metrics, so no vessel's clock is another's.
    """

    container = DelimitedContainer(kind="delimited", encoding="utf-8", delimiter="comma")

    def _groups(self, runs: Sequence[RunTable]) -> list[tuple[RunTable, Clock]]:
        return [(run, clock) for run in runs for clock in run.clocks]

    def _header(self, runs: Sequence[RunTable]) -> list[str]:
        header = []
        for run, clock in self._groups(runs):
            header.append(f"{clock.time_column} {run.name}")
            for metric in clock.metrics:
                name, unit = split_unit(metric)
                header.append(_bracketed(f"{name} {run.name}", unit))
        return header

    def rows(self, runs: Sequence[RunTable]) -> list[list[str]]:
        """Return the header and one row per reading index, blank where a group has ended."""
        groups = self._groups(runs)
        rows = [self._header(runs)]
        for index in range(max(len(clock.times) for _, clock in groups)):
            row: list[str] = []
            for _, clock in groups:
                if index >= len(clock.times):
                    row.extend([""] * (1 + len(clock.metrics)))
                    continue
                row.append(_number(clock.times[index]))
                row.extend(_number(value) for value in clock.rows[index])
            rows.append(row)
        return rows

    def answers(self, runs: Sequence[RunTable]) -> list[Answer]:
        """Return, for each run, the profile that reads its vessel's columns of the file."""
        columns: list[Column] = []
        for run, clock in self._groups(runs):
            position = len(columns)
            columns.append(TimeColumn(role="time", time=_elapsed("h")))
            columns.extend(
                ValueColumn(role="value", time_column=position, series=run.name)
                for _ in clock.metrics
            )
        find = self._header(runs)
        return [
            Answer(run, answer_profile(self.container, find, columns, select=run.name), None)
            for run in runs
        ]


def _elapsed(unit: ElapsedUnit) -> Elapsed:
    return Elapsed(kind="elapsed", unit=unit)


_Writer = _SideBySide | _Long | _Vendor | _Vessels | StackedBlocks | WorkbookLayout
_WRITERS: dict[Layout, _Writer] = {
    Layout.TIDY: _SideBySide("utf-8", "comma", _elapsed("h"), lambda c: c.time_column),
    Layout.EUROPEAN: _SideBySide(
        "cp1252",
        "semicolon",
        Timestamp(kind="timestamp", format="dd.mm.yyyy hh:mm:ss"),
        lambda c: "Zeitstempel",
        decimal=",",
        zone="Europe/Berlin",
        respell={"C": "°C", "um": "µm"},
    ),
    Layout.PREAMBLE_UNITS_ROW: _SideBySide(
        "utf-8", "comma", _elapsed("h"), lambda c: "Time", units="row_below_header", preamble=True
    ),
    Layout.TAB_UTF16: _SideBySide(
        "utf-16", "tab", _elapsed("h"), lambda c: "Time [h]", brackets="[]"
    ),
    Layout.LONG: _Long(),
    Layout.ELAPSED_DAYS: _SideBySide("utf-8", "comma", _elapsed("d"), lambda c: "Duration (d)"),
    Layout.ELAPSED_SECONDS: _SideBySide("utf-8", "comma", _elapsed("s"), lambda c: "Elapsed"),
    Layout.VENDOR: _Vendor(),
    Layout.STACKED: _SideBySide(
        "utf-8", "comma", _elapsed("h"), lambda c: c.time_column, key="Vessel"
    ),
    Layout.VESSELS_SIDE_BY_SIDE: _Vessels(),
    Layout.VESSEL_BLOCKS: StackedBlocks(),
    Layout.WORKBOOK_TITLE_BLOCK: workbook_layouts.TITLE_BLOCK,
    Layout.WORKBOOK_MERGED_HEADER: workbook_layouts.MERGED_HEADER,
    Layout.WORKBOOK_TYPED_DATES: workbook_layouts.TYPED_DATES,
    Layout.WORKBOOK_TYPED_DURATIONS: workbook_layouts.TYPED_DURATIONS,
    Layout.WORKBOOK_SHEETS: workbook_layouts.SHEETS,
    Layout.WORKBOOK_FORMULAS: workbook_layouts.FORMULAS,
}
WORKBOOK_LAYOUTS = frozenset(
    layout for layout, writer in _WRITERS.items() if isinstance(writer, WorkbookLayout)
)
_SEVERAL = (
    Layout.STACKED,
    Layout.VESSELS_SIDE_BY_SIDE,
    Layout.VESSEL_BLOCKS,
    Layout.WORKBOOK_SHEETS,
)


def _held(runs: Sequence[RunTable], layout: Layout) -> Sequence[RunTable]:
    if not runs or (len(runs) > 1 and layout not in _SEVERAL):
        raise ValueError(f"layout {layout} holds one run; only {', '.join(_SEVERAL)} hold several")
    return runs


def render(runs: Sequence[RunTable], layout: Layout) -> bytes:
    """Return the file a layout writes for the runs it holds.

    Only ``stacked``, ``vessels_side_by_side``, ``vessel_blocks`` and ``workbook_sheets``
    hold several runs.
    """
    writer = _WRITERS[layout]
    held = _held(runs, layout)
    if isinstance(writer, WorkbookLayout | StackedBlocks):
        return writer.write(held)
    return _encode(writer.container, writer.rows(held))


def answers(runs: Sequence[RunTable], layout: Layout) -> list[Answer]:
    """Return the answer key for each run of the file ``render`` writes for the same runs."""
    writer, held = _WRITERS[layout], _held(runs, layout)
    if isinstance(writer, _Vessels | StackedBlocks):
        return writer.answers(held)
    return [writer.answer(run) for run in held]


def files(runs: Sequence[RunTable], layout: Layout) -> list[list[RunTable]]:
    """Return the runs each file holds when a corpus is written in a layout.

    ``stacked``, ``vessels_side_by_side``, ``vessel_blocks`` and ``workbook_sheets`` write
    the runs that share their series groups into one file, so a file of stacked,
    side-by-side or blocked vessels, or a workbook of one sheet per vessel, holds every run
    of one process model; every other layout writes one run a file.
    """
    if layout not in _SEVERAL:
        return [[run] for run in runs]
    stacks: dict[tuple[tuple[str, tuple[str, ...]], ...], list[RunTable]] = {}
    for run in runs:
        signature = tuple((clock.time_column, clock.metrics) for clock in run.clocks)
        stacks.setdefault(signature, []).append(run)
    return list(stacks.values())
