"""Layout writers: generated runs rendered as the exports other software writes.

A layout writer is the inverse of a layout profile. ``render`` writes the runs one file
holds; ``answers`` returns, for each of them, the grammar 1 profile that reads it back and
the channels that profile reads, which is the answer key a reading is compared with.
"""

from __future__ import annotations

import csv
import io
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from zoneinfo import ZoneInfo

from app.core.layout_profile.grammar import (
    Column,
    Container,
    Delimiter,
    Elapsed,
    ElapsedUnit,
    Encoding,
    Header,
    IdentifierColumn,
    LayoutProfile,
    NumberFormat,
    Series,
    SeriesKeyColumn,
    TagColumn,
    TimeColumn,
    TimeEncoding,
    Timestamp,
    UnitColumn,
    Units,
    ValueColumn,
)
from scripts.synth_data.run_table import CONTROLLED, TEMPERATURE, Clock, RunTable, split_unit

_HOURS_PER_UNIT = {"h": (1, 1), "d": (24, 1), "s": (1, 3600)}
_CODECS = {"utf-8": "utf-8", "utf-16": "utf-16", "cp1252": "cp1252"}
_DELIMITERS = {"comma": ",", "semicolon": ";", "tab": "\t"}
_ACTUATORS = {"pH": "Base Weight (kg)", "DO (%)": "Agitation (RPM)"}
_PATTERNS = {"dd.mm.yyyy hh:mm:ss": "%d.%m.%Y %H:%M:%S", "iso8601": "%Y-%m-%d %H:%M:%S"}

Reading = tuple[str, str | None, float | datetime, float]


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


@dataclass(frozen=True)
class Channel:
    """One channel an answer profile reads.

    Attributes:
        label: The column name the executor reports: the header text, or a long table's tag.
        unit: The unit as the file writes it.
        metric: The run's metric whose readings, or whose recorded setpoint, it carries.
        setpoint: Whether it carries the metric's recorded setpoint instead of its readings.
    """

    label: str
    unit: str | None
    metric: str
    setpoint: bool = False


@dataclass(frozen=True)
class Answer:
    """The answer key for one run of a rendered file.

    Attributes:
        run: The run the profile reads.
        profile: The grammar 1 profile that reads it.
        timezone: The upload zone that places the file's naive timestamps.
        channels: Every channel the profile reads.
    """

    run: RunTable
    profile: LayoutProfile
    timezone: str | None
    channels: tuple[Channel, ...]

    def when(self, hours: float) -> float | datetime:
        """Return what the executor must report for an elapsed time: an instant or hours.

        An elapsed column holds the number of its unit nearest the run's hours, so the
        hours it gives back are that number times the unit, which for days can differ from
        the run's hours in the last bit.
        """
        column = self.profile.columns[self.profile.positions("time")[0]]
        assert isinstance(column, TimeColumn)
        if isinstance(column.time, Timestamp):
            return self.run.instant(hours)
        assert isinstance(column.time, Elapsed)
        multiplier, divisor = _HOURS_PER_UNIT[column.time.unit]
        return _in_unit(hours, column.time.unit) * multiplier / divisor

    def readings(self) -> Counter[Reading]:
        """Return the run's known values as the executor must read them under the profile."""
        expected: Counter[Reading] = Counter()
        for channel in self.channels:
            clock = self.run.clock_of(channel.metric)
            if channel.setpoint:
                points = [
                    (hours, self.run.setpoint(channel.metric, hours)) for hours in clock.times
                ]
            else:
                points = clock.readings(channel.metric)
            expected.update((channel.label, channel.unit, self.when(h), v) for h, v in points)
        return expected


def _in_unit(hours: float, unit: str) -> float:
    multiplier, divisor = _HOURS_PER_UNIT[unit]
    return float(Decimal(repr(hours)) * divisor / multiplier)


def _number(value: float | None, decimal: str = ".") -> str:
    return "" if value is None else repr(value).replace(".", decimal)


def _wall(instant: datetime, zone: str, pattern: str) -> str:
    local = instant.astimezone(ZoneInfo(zone))
    fraction = f".{local.microsecond:06d}" if local.microsecond else ""
    return local.strftime(pattern) + fraction


def _profile(
    container: Container,
    find: Sequence[str],
    columns: Sequence[Column],
    *,
    units: Units = "in_header",
    decimal: str = ".",
    long: bool = False,
    select: str | None = None,
) -> LayoutProfile:
    return LayoutProfile(
        grammar_version=1,
        container=container,
        header=Header(find=tuple(find)),
        units=units,
        number=NumberFormat(decimal=decimal),
        columns=tuple(columns),
        shape="long" if long else "wide",
        series=None if select is None else Series(select=select),
        target="timeseries",
    )


def _encode(container: Container, rows: list[list[str]]) -> bytes:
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
    def container(self) -> Container:
        """Return the file's encoding and delimiter."""
        return Container(kind="delimited", encoding=self.encoding, delimiter=self.delimiter)

    def _channel(self, metric: str) -> Channel:
        name, unit = split_unit(metric)
        written = None if unit is None else self.respell.get(unit, unit)
        if self.units == "row_below_header":
            return Channel(name, written, metric)
        return Channel(_bracketed(name, written, self.brackets), written, metric)

    def _time(self, run: RunTable, hours: float) -> str:
        if isinstance(self.time, Elapsed):
            return _number(_in_unit(hours, self.time.unit), self.decimal)
        assert self.zone is not None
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
        """Return the profile that reads one run of the file, and its channels."""
        columns: list[Column] = [] if self.key is None else [SeriesKeyColumn(role="series_key")]
        for clock in run.clocks:
            position = len(columns)
            columns.append(TimeColumn(role="time", time=self.time))
            columns.extend(ValueColumn(role="value", time_column=position) for _ in clock.metrics)
        profile = _profile(
            self.container,
            self._header(run),
            columns,
            units=self.units,
            decimal=self.decimal,
            select=None if self.key is None else run.name,
        )
        channels = tuple(self._channel(m) for clock in run.clocks for m in clock.metrics)
        return Answer(run, profile, self.zone, channels)


class _Long:
    """A long table: one row per reading, naming its channel and unit, at a UTC instant."""

    container = Container(kind="delimited", encoding="utf-8", delimiter="comma")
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
        """Return the profile that reads the file, and its channels."""
        columns = (
            IdentifierColumn(role="identifier"),
            TimeColumn(role="time", time=Timestamp(kind="timestamp", format="iso8601")),
            TagColumn(role="tag"),
            ValueColumn(role="value", time_column=1),
            UnitColumn(role="unit"),
        )
        profile = _profile(self.container, self.header, columns, units="none", long=True)
        channels = tuple(
            Channel(*split_unit(metric), metric) for clock in run.clocks for metric in clock.metrics
        )
        return Answer(run, profile, None, channels)


class _Vendor:
    """A controller's online export: ``.PV`` readings beside ``.SP`` and ``.Out`` columns.

    A controlled metric's ``.SP`` column carries the setpoint the run recorded, and its
    ``.Out`` column carries the actuator the run records for that loop, so a setpoint or an
    output read as the measurement gives readings the run does not have.
    """

    container = Container(kind="delimited", encoding="utf-8", delimiter="comma")
    zone = "America/Chicago"

    def _channels(self, run: RunTable) -> list[Channel]:
        clock = run.clock_of(TEMPERATURE)
        actuators = {loop: out for loop, out in _ACTUATORS.items() if out in clock.metrics}
        channels = []
        for metric in clock.metrics:
            if metric in actuators.values():
                continue
            name, unit = split_unit(metric)
            channels.append(Channel(_bracketed(f"{name}.PV", unit, "[]"), unit, metric))
            if metric in CONTROLLED:
                channels.append(Channel(_bracketed(f"{name}.SP", unit, "[]"), unit, metric, True))
            if metric in actuators:
                out_unit = split_unit(actuators[metric])[1]
                label = _bracketed(f"{name}.Out", out_unit, "[]")
                channels.append(Channel(label, out_unit, actuators[metric]))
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
        """Return the profile that reads the file, and its channels."""
        channels = tuple(self._channels(run))
        columns: list[Column] = [
            TimeColumn(role="time", time=Timestamp(kind="timestamp", format="iso8601"))
        ]
        columns.extend(ValueColumn(role="value", time_column=0) for _ in channels)
        find = ["Timestamp", *(channel.label for channel in channels)]
        return Answer(run, _profile(self.container, find, columns), self.zone, channels)


def _elapsed(unit: ElapsedUnit) -> Elapsed:
    return Elapsed(kind="elapsed", unit=unit)


_WRITERS: dict[Layout, _SideBySide | _Long | _Vendor] = {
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
}


def _held(runs: Sequence[RunTable], layout: Layout) -> Sequence[RunTable]:
    if not runs or (len(runs) > 1 and layout is not Layout.STACKED):
        raise ValueError(f"layout {layout} holds one run; only stacked holds several")
    return runs


def render(runs: Sequence[RunTable], layout: Layout) -> bytes:
    """Return the file a layout writes for the runs it holds; only ``stacked`` holds several."""
    writer = _WRITERS[layout]
    return _encode(writer.container, writer.rows(_held(runs, layout)))


def answers(runs: Sequence[RunTable], layout: Layout) -> list[Answer]:
    """Return the answer key for each run of the file ``render`` writes for the same runs."""
    return [_WRITERS[layout].answer(run) for run in _held(runs, layout)]


def files(runs: Sequence[RunTable], layout: Layout) -> list[list[RunTable]]:
    """Return the runs each file holds when a corpus is written in a layout.

    ``stacked`` writes the runs that share their series groups into one file, so a file of
    stacked vessels holds every run of one process model; every other layout writes one
    run a file.
    """
    if layout is not Layout.STACKED:
        return [[run] for run in runs]
    stacks: dict[tuple[tuple[str, tuple[str, ...]], ...], list[RunTable]] = {}
    for run in runs:
        signature = tuple((clock.time_column, clock.metrics) for clock in run.clocks)
        stacks.setdefault(signature, []).append(run)
    return list(stacks.values())
