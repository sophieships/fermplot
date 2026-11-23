"""A controller's export that stacks one table per vessel, each below its own marker line.

The file follows the structure of a multi-vessel bioreactor controller's export: an info
block, one ``[TrackData<n>]`` block per vessel whose header names the vessel in every
column, an events block, and a setup block per vessel whose profile table holds lines of
blank cells. Every number and text in it is generated from the runs it holds.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from app.core.layout_profile.blocks import Blocks, ReadBlock
from app.core.layout_profile.columns import Column, Elapsed, TimeColumn, UnreadColumn, ValueColumn
from app.core.layout_profile.grammar import DelimitedContainer
from scripts.synth_data.answer_key import Answer, answer_profile
from scripts.synth_data.run_table import CONTROLLED, RunTable, split_unit

WIDTH = 41
INOCULATION_ROW = 3
BLANK_INOCULATION_EVERY = 7
_STAMP = "%Y-%m-%d %H:%M:%S"
_EPOCH = datetime(1899, 12, 30, tzinfo=UTC)
_RESPELL = {"C": "°C"}
_UNREAD = ("[End]", "[Events]", "[Info]", "[Profiles]", "[TrackData]")

Cell = str | float | None


def _number(value: float) -> str:
    """Return a number as the controller writes it: a leading space, no leading zero."""
    text = repr(value).upper().removesuffix(".0")
    text = text.replace("0.", ".", 1) if text.startswith(("0.", "-0.")) else text
    return text if text.startswith("-") else f" {text}"


def _quoted(cells: Sequence[str]) -> str:
    return ";".join(f'"{cell}"' for cell in cells)


def _line(cells: Sequence[Cell]) -> str:
    return ";".join(
        '""' if cell is None else _number(cell) if isinstance(cell, float) else cell
        for cell in cells
    )


def _inoculation(index: int, hours: float, inoculated: float) -> str | None:
    if hours < inoculated:
        return "1899-12-30 00:00:00" if index < 2 else None
    if index % BLANK_INOCULATION_EVERY == 0:
        return None
    return (_EPOCH + timedelta(hours=hours - inoculated)).strftime(_STAMP)


def _controlled(run: RunTable) -> list[str]:
    return [metric for clock in run.clocks for metric in clock.metrics if metric in CONTROLLED]


class StackedBlocks:
    """Several runs in one semicolon file, each run's readings in a block of its own.

    A block's rows are the union of its run's clock times, read against ``Duration`` in
    days; a metric's cell is blank where its clock has no reading at that time. A
    controlled metric's ``.SP`` column carries the setpoint the run recorded. The
    inoculation time is a constant zero date or blank before inoculation, and blank on
    some rows after it, so no profile reads it as a clock.
    """

    container = DelimitedContainer(kind="delimited", encoding="latin-1", delimiter="semicolon")

    def _channels(self, run: RunTable) -> list[tuple[str, bool]]:
        channels = []
        for clock in run.clocks:
            for metric in clock.metrics:
                channels.append((metric, False))
                if metric in CONTROLLED:
                    channels.append((metric, True))
        return channels

    def _header(self, run: RunTable, vessel: int) -> list[str]:
        header = ["Timestamp", "Duration", f"Unit {vessel}.Inoculation Time []"]
        for metric, setpoint in self._channels(run):
            name, unit = split_unit(metric)
            named = f"Unit {vessel}.{name}{'.SP' if setpoint else '.PV'}"
            header.append(named if unit is None else f"{named} [{_RESPELL.get(unit, unit)}]")
        filler = range(1, WIDTH - len(header) + 1)
        return [*header, *(f"Unit {vessel}.Aux{index}.PV []" for index in filler)]

    def _rows(self, run: RunTable) -> list[list[Cell]]:
        readings = {
            metric: dict(zip(clock.times, (row[position] for row in clock.rows), strict=True))
            for clock in run.clocks
            for position, metric in enumerate(clock.metrics)
        }
        times = sorted({hours for clock in run.clocks for hours in clock.times})
        inoculated = times[min(INOCULATION_ROW, len(times) - 1)]
        rows = []
        for index, hours in enumerate(times):
            stamp = run.instant(hours).strftime(_STAMP)
            row: list[Cell] = [stamp, hours / 24, _inoculation(index, hours, inoculated)]
            for metric, setpoint in self._channels(run):
                if hours not in readings[metric]:
                    row.append(None)
                elif setpoint:
                    row.append(float(run.setpoint(metric, hours)))
                else:
                    row.append(readings[metric][hours])
            rows.append(row + [None] * (WIDTH - len(row)))
        return rows

    def write(self, runs: Sequence[RunTable]) -> bytes:
        """Return the file: info, a track data block per run, events and a setup per run."""
        lines = ['"[Info]"', _quoted(["Product", "Version", "Timestamp"])]
        lines += [f'"Synthetic";"1.0";{runs[0].start.strftime(_STAMP)}', "", '"[TrackData]"', ""]
        for vessel, run in enumerate(runs, start=1):
            lines += [f'"[TrackData{vessel}]"', _quoted(self._header(run, vessel))]
            lines += [_line(row) for row in self._rows(run)]
            lines += ["", ""]
        lines += ['"[Events]"', _quoted(["No", "Timestamp", "Text"]), "", '"[End]"', ""]
        for vessel, run in enumerate(runs, start=1):
            lines += [f'"[Setup{vessel}]"', '"[Profiles]"']
            lines.append(_quoted(["Identifier", "Unit", "Kind", "Source"]))
            for metric in _controlled(run):
                name, unit = split_unit(metric)
                written = name if unit is None else _RESPELL.get(unit, unit)
                profile = _quoted([name, written, "Constant", "Runtime"])
                lines.append(f'{profile};"";{_number(float(run.setpoint(metric, 0.0)))}')
                lines.append(_quoted([""] * 6))
            lines.append("")
        return "\r\n".join(lines).encode(self.container.encoding)

    def answers(self, runs: Sequence[RunTable]) -> list[Answer]:
        """Return, for each run, the profile that reads its vessel's block."""
        first = self._header(runs[0], 1)
        columns: list[Column] = [
            UnreadColumn(role="unread", reason="text"),
            TimeColumn(role="time", time=Elapsed(kind="elapsed", unit="d")),
            UnreadColumn(role="unread", reason="other"),
            *(ValueColumn(role="value", time_column=1) for _ in first[3:]),
        ]
        read = tuple(
            ReadBlock(
                marker=f"[TrackData{vessel}]",
                series=str(vessel),
                header=None if vessel == 1 else tuple(self._header(run, vessel)),
            )
            for vessel, run in enumerate(runs, start=1)
        )
        setups = tuple(f"[Setup{vessel}]" for vessel in range(1, len(runs) + 1))
        blocks = Blocks(read=read, unread=(*_UNREAD, *setups))
        return [
            Answer(
                run,
                answer_profile(self.container, first, columns, select=str(vessel), blocks=blocks),
                None,
            )
            for vessel, run in enumerate(runs, start=1)
        ]
