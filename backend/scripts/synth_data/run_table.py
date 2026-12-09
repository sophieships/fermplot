"""A generated run's known values, read back from its tidy CSV and its truth sidecar.

The truth sidecar holds no readings. It names each series group's time column and
metrics and the conditions the run recorded; the readings live only in the tidy CSV.
"""

from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from scripts.synth_data.models import SeriesGroup, SyntheticRunManifest

EPOCH = datetime(2025, 1, 6, 7, 0, tzinfo=UTC)
_TRAILING_UNIT = re.compile(r"(?P<name>.*\S) \((?P<unit>[^()]+)\)")
_SETPOINT_KEYS = {"pH": "ph_setpoint", "DO (%)": "do_setpoint_percent"}
TEMPERATURE = "Temperature (C)"
CONTROLLED = (TEMPERATURE, *_SETPOINT_KEYS)


def split_unit(metric: str) -> tuple[str, str | None]:
    """Return a metric's name and the unit its trailing ``(…)`` states, or None."""
    match = _TRAILING_UNIT.fullmatch(metric)
    if match is None:
        return metric, None
    return match["name"], match["unit"]


@dataclass(frozen=True)
class Clock:
    """One series group: its time column, its metrics and their readings at each time.

    Attributes:
        time_column: The tidy CSV's header for the group's time column.
        metrics: The tidy CSV's headers for the group's metrics, in order.
        times: The elapsed hours of each row.
        rows: One reading per metric for each time; None where the tidy CSV is blank.
    """

    time_column: str
    metrics: tuple[str, ...]
    times: tuple[float, ...]
    rows: tuple[tuple[float | None, ...], ...]

    def readings(self, metric: str) -> list[tuple[float, float]]:
        """Return the elapsed hours and value of every reading one metric has."""
        position = self.metrics.index(metric)
        return [
            (hours, value)
            for hours, row in zip(self.times, self.rows, strict=True)
            if (value := row[position]) is not None
        ]


@dataclass(frozen=True)
class RunTable:
    """The known values of one generated run.

    Attributes:
        name: The run's name, which a file holding several runs uses as its key.
        start: The UTC instant of elapsed hour zero.
        clocks: The run's series groups in tidy CSV order.
        recorded: The truth sidecar's ``recorded_conditions``.
    """

    name: str
    start: datetime
    clocks: tuple[Clock, ...]
    recorded: dict[str, Any]

    def instant(self, hours: float) -> datetime:
        """Return the UTC instant an elapsed time names."""
        return self.start + timedelta(hours=hours)

    def clock_of(self, metric: str) -> Clock:
        """Return the clock a metric is read against."""
        return next(clock for clock in self.clocks if metric in clock.metrics)

    def setpoint(self, metric: str, hours: float) -> float:
        """Return the setpoint the run recorded for a controlled metric at an elapsed time."""
        if metric != TEMPERATURE:
            return self.recorded[_SETPOINT_KEYS[metric]]
        shift = self.recorded.get("temperature_shift_h")
        if shift is not None and hours >= shift:
            return self.recorded["production_temperature_c"]
        return self.recorded["temperature_c"]


def _clock(group: SeriesGroup, cells: list[list[str]]) -> Clock:
    count = next((index for index, row in enumerate(cells) if not row[0]), len(cells))
    if any(any(row) for row in cells[count:]):
        raise ValueError(f"group {group.name!r} has a reading below its last time")
    return Clock(
        time_column=group.time_column,
        metrics=tuple(group.metrics),
        times=tuple(float(row[0]) for row in cells[:count]),
        rows=tuple(
            tuple(float(cell) if cell else None for cell in row[1:]) for row in cells[:count]
        ),
    )


def read_run(directory: Path, entry: SyntheticRunManifest) -> RunTable:
    """Return the known values of one manifest entry's run.

    Raises:
        ValueError: When the tidy CSV's header is not the truth sidecar's series groups
            side by side, or a group has a reading below its last time.
    """
    if entry.truth_path is None:
        raise ValueError(f"{entry.csv_path}: missing truth_path in the manifest")
    truth = json.loads((directory / entry.truth_path).read_text())
    groups = [SeriesGroup.model_validate(group) for group in truth["series_groups"]]
    with (directory / entry.csv_path).open(newline="") as handle:
        header, *body = csv.reader(handle)
    expected = [cell for group in groups for cell in (group.time_column, *group.metrics)]
    if header != expected:
        raise ValueError(f"{entry.csv_path}: the header is not the truth sidecar's series groups")
    clocks = []
    start = 0
    for group in groups:
        width = 1 + len(group.metrics)
        clocks.append(_clock(group, [row[start : start + width] for row in body]))
        start += width
    return RunTable(
        name=entry.run_name,
        start=EPOCH + timedelta(days=entry.run_start_day or 0),
        clocks=tuple(clocks),
        recorded=truth["recorded_conditions"],
    )


def read_corpus(directory: Path) -> list[RunTable]:
    """Return the known values of every run a corpus directory's manifest lists."""
    lines = (directory / "manifest.jsonl").read_text().splitlines()
    return [
        read_run(directory, SyntheticRunManifest.model_validate_json(line))
        for line in lines
        if line.strip()
    ]
