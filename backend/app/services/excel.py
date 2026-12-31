"""Write typed worksheets from a snapshot of the selected readings."""

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import chain, groupby
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from typing import Any

import numpy as np
from numpy.typing import NDArray
from xlsxwriter import Workbook

from app.kernel.refusals import Refusal, RefusalKind
from app.schemas.meeting_sheet import MeetingSheet
from app.services.channel_fetch import EPOCH, MICROSECOND

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_ROWS = 1_048_576


class Sheet:
    def __init__(
        self, book: Workbook, title: str, headers: list[str], notices: list[tuple[str, str]]
    ) -> None:
        if len(headers) > 16_384:
            raise Refusal(
                RefusalKind.TOO_LARGE,
                "excel_column_limit",
                message="Too many columns for Excel. Select fewer runs or download CSV.",
            )
        self.book = book
        self.title = title
        self.headers = headers
        self.notices = notices
        self.heading = book.add_format({"bold": True, "font_color": "white", "bg_color": "#18585B"})
        self.date = book.add_format({"num_format": "yyyy-mm-dd hh:mm:ss.000"})
        self.part = 0
        self._start()

    def _start(self) -> None:
        self.part += 1
        title = self.title if self.part == 1 else f"{self.title} {self.part}"
        if self.part > 1:
            self.notices.append(
                (
                    "Continuation",
                    f"{self.title} reached Excel’s row limit. Data continues on {title}.",
                )
            )
        self.sheet = self.book.add_worksheet(title)
        self.sheet.freeze_panes(1, 0)
        for i, label in enumerate(self.headers):
            self.sheet.set_column(
                i, i, min(64, max(18, len(label) + 3, 28 if "UTC" in label else 0))
            )
            self.sheet.write_string(0, i, label, self.heading)
        self.row = 1

    def append(self, values: Iterable[Any], extra: Iterable[tuple[int, Any]] = ()) -> None:
        if self.row == MAX_ROWS:
            self._start()
        for i, value in chain(enumerate(values), extra):
            if value is None:
                continue
            if isinstance(value, datetime):
                utc = value.astimezone(UTC)
                if utc.year < 1900:
                    self.sheet.write_string(self.row, i, utc.isoformat())
                else:
                    self.sheet.write_datetime(self.row, i, utc.replace(tzinfo=None), self.date)
            elif isinstance(value, int | float):
                self.sheet.write_number(self.row, i, value)
            else:
                text = str(value)
                if len(text) > 16000:
                    reference = f"{self.sheet.name} row {self.row + 1} · {self.headers[i]}"
                    for start in range(0, len(text), 16000):
                        self.notices.append((reference, text[start : start + 16000]))
                    text = f"See About · {reference}"
                self.sheet.write_string(self.row, i, text)
        self.row += 1


@dataclass(frozen=True)
class ExcelSeries:
    run: int
    metric: str
    unit: str | None
    identity: str
    label: str
    original_count: int | None = None


@dataclass
class OnlineGrid:
    """Complete columns on the same strictly increasing run-relative time axis."""

    frame: str
    hours: NDArray[np.float64]
    columns: list[NDArray[np.float64]]

    def spill(self, spool: sqlite3.Connection) -> None:
        """Return earlier columns to the wide pivot when a later one needs alignment."""
        for index, values in enumerate(self.columns):
            spool.executemany(
                "INSERT INTO readings(kind,series,frame,hours,value) VALUES ('Online',?,?,?,?)",
                (
                    (index, self.frame, hour, value)
                    for hour, value in zip(memoryview(self.hours), memoryview(values), strict=True)
                ),
            )


class ExcelData:
    """Spool readings before releasing the read transaction and sorting for both layouts."""

    def __init__(self, spool: sqlite3.Connection, version: str) -> None:
        self.spool = spool
        self.meeting: MeetingSheet | None = None
        self.online_grid: OnlineGrid | None = None
        self.summary: list[dict[str, Any]] = []
        self.about: list[tuple[str, object]] = [
            ("fermPlot", version),
            (
                "Wide sheets",
                "Exact times only. Repeated readings occupy separate rows. No gaps filled.",
            ),
        ]
        self.exclusions: list[tuple[str, str | None, str, int | None]] = []
        self.events: list[tuple[Any, ...]] = []
        self.comparison: list[tuple[Any, ...]] = []
        self.clock = False
        self.notice: str | None = None
        self.about.append(
            (
                "Occurrence",
                "Counts within each column only. Match samples and repeats using Offline tidy.",
            )
        )
        self.columns: dict[str, dict[ExcelSeries, int]] = {"Online": {}, "Offline": {}}
        spool.execute("""CREATE TABLE readings (
            kind, series, frame, hours, stamp, value, quality, source, reason,
            reported, reported_unit, censoring, sample_id, repeat
        )""")

    def settings(self, name: str, value: object) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                self.settings(f"{name} · {key.replace('_', ' ')}", item)
        elif isinstance(value, list):
            for n, item in enumerate(value, 1):
                self.settings(f"{name} {n}", item)
        elif value is not None:
            self.about.append((name, str(value) if isinstance(value, bool) else value))

    def column(self, kind: str, series: ExcelSeries) -> int:
        columns = self.columns[kind]
        number = columns.setdefault(series, len(columns))
        if number >= 16384 - (5 if kind == "Offline" else 4):
            raise Refusal(
                RefusalKind.TOO_LARGE,
                "excel_column_limit",
                message="Too many series for Excel. Select fewer runs or download CSV.",
            )
        return number

    def add(self, rows: Iterable[tuple[Any, ...]]) -> None:
        self.spool.executemany("INSERT INTO readings VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)

    def _readings(
        self, book: Workbook, kind: str, names: list[str], notices: list[tuple[str, str]]
    ) -> None:
        columns = list(self.columns[kind])
        ordered = sorted(range(len(columns)), key=lambda i: columns[i].run)
        headings = []
        for i in ordered:
            col = columns[i]
            title = f"{names[col.run]} · {col.metric}"
            if col.unit is not None:
                title += f" ({col.unit})"
            if col.label:
                title += f" · {col.label}"
            headings.append(f"{title} · S{i + 1}")
            self.about.append((f"{kind} S{i + 1}", f"{title} — {col.identity}"))
        axes = ["Frame", "Time (h)", "Timestamp (UTC)", "Occurrence"]
        offline = kind == "Offline"
        if offline:
            axes.append("Sample")
        positions = {index: position for position, index in enumerate(ordered, len(axes))}
        wide = Sheet(book, f"{kind} wide", [*axes, *headings], notices)
        if not offline and self.online_grid is not None:
            grid = self.online_grid
            for hour, *values in zip(
                memoryview(grid.hours), *map(memoryview, grid.columns), strict=True
            ):
                wide.append((grid.frame, hour, None, 1, *values))
            self.about.append(("Online wide · bad readings omitted", 0))
            return
        tidy = (
            None
            if self.notice is not None and not offline
            else Sheet(
                book,
                f"{kind} tidy",
                [
                    "Run",
                    "Metric",
                    "Unit",
                    "Frame",
                    "Time (h)",
                    "Occurrence",
                    "Value",
                    "Quality",
                    "Sample" if offline else "Source row",
                    "Unavailable reason",
                    "Series",
                    "Timestamp (UTC)",
                    "Sampling",
                    "Original count",
                    "Treatment",
                    *(
                        [
                            "Sample ID",
                            "Repeat number",
                            "Reported value",
                            "Reported unit",
                            "Censoring",
                            "Text value",
                        ]
                        if kind == "Offline"
                        else []
                    ),
                ],
                notices,
            )
        )
        rows = self.spool.execute(
            """
            SELECT frame, CASE WHEN ? THEN stamp ELSE hours END AS coordinate,
                   sample_id,
                   series, hours, stamp, value, quality, source, reason,
                   reported, reported_unit, censoring, sample_id, repeat
            FROM readings WHERE kind=? ORDER BY 1,2,
                CASE WHEN NOT ? AND hours IS NULL THEN stamp END,3,series,repeat,rowid
        """,
            (self.clock, kind, self.clock),
        )
        bad = 0
        for (frame, coordinate, _), group in groupby(rows, key=lambda row: row[:3]):
            pivot: list[dict[int, object]] = []
            clock = None
            source = None
            for index, points in groupby(group, key=lambda row: row[3]):
                col = columns[index]
                for n, row in enumerate(points):
                    (
                        hours,
                        stamp,
                        value,
                        quality,
                        source,
                        reason,
                        reported,
                        unit,
                        censoring,
                        sample_id,
                        repeat,
                    ) = row[4:]
                    instant = EPOCH + stamp * MICROSECOND if stamp is not None else None
                    if self.clock or coordinate is None:
                        clock = instant
                    if tidy:
                        tidy.append(
                            [
                                names[col.run],
                                col.metric,
                                col.unit,
                                frame,
                                hours,
                                n + 1,
                                value,
                                quality,
                                source,
                                reason,
                                f"S{index + 1}",
                                instant,
                                "downsampled" if col.original_count is not None else None,
                                col.original_count,
                                self.summary[col.run].get("Treatment"),
                                sample_id,
                                repeat,
                                reported if not isinstance(reported, str) else None,
                                unit,
                                censoring,
                                reported if isinstance(reported, str) else None,
                            ]
                        )
                    if quality == "bad":
                        bad += 1
                        continue
                    if isinstance(reported, str):
                        value = reported
                    if censoring:
                        sign = {"left": "<", "right": ">"}[censoring]
                        value = f"{sign}{reported}"
                        if unit != col.unit:
                            value += f" {unit or '(unit unknown)'}"
                    while len(pivot) <= n:
                        pivot.append({})
                    pivot[n][positions[index]] = value
            for occurrence, values in enumerate(pivot, 1):
                if values:
                    wide.append(
                        [
                            frame,
                            None if self.clock else coordinate,
                            clock,
                            occurrence,
                            *([source] if offline else []),
                        ],
                        values.items(),
                    )
        self.about.append((f"{kind} wide · bad readings omitted", bad))

    def _write(self, book: Workbook) -> None:
        notices: list[tuple[str, str]] = []
        headers = list(dict.fromkeys(k for row in self.summary for k in row))
        summary = Sheet(book, "Summary", headers or ["Run"], notices)
        for row in self.summary:
            summary.append(row.get(key) for key in headers)
        if self.meeting:
            table = Sheet(book, "Meeting table", [*self.meeting.headers, "Run ID"], notices)
            for row, run_id in zip(self.meeting.rows, self.meeting.run_ids, strict=True):
                table.append([*row, run_id])
        names = [row["Run"] for row in self.summary]
        for kind in ("Online", "Offline"):
            self._readings(book, kind, names, notices)
        events = Sheet(
            book,
            "Events",
            ["Run", "Event", "Time (UTC)", "Description", "Kind", "Raw time"],
            notices,
        )
        for event in self.events:
            events.append(event)
        if self.comparison:
            treatments = Sheet(
                book,
                "Treatments",
                [
                    "Treatment",
                    "Source",
                    "Metric",
                    "Unit",
                    "Method",
                    "Basis",
                    "Metric version",
                    "Time (h)",
                    "n",
                    "Mean",
                    "SD",
                    "Min",
                    "Max",
                ],
                notices,
            )
            for point in self.comparison:
                treatments.append(point)
        about = Sheet(
            book, "About", ["Setting", "Value", "Run", "Metric", "Reason", "Count"], notices
        )
        about.sheet.set_column(0, 0, 36)
        about.sheet.set_column(1, 1, 100)
        for message in tuple(notices):
            about.append(message)
        for setting, value in self.about:
            if isinstance(value, str) and len(value) > 16000:
                for start in range(0, len(value), 16000):
                    about.append([setting, value[start : start + 16000]])
            else:
                about.append([setting, value])
        for row in self.exclusions:
            about.append(["Excluded", None, *row])
        columns = {kind: list(cols) for kind, cols in self.columns.items()}
        for kind, series, reason, count in self.spool.execute("""
            SELECT kind, series, CASE WHEN quality='bad' THEN 'bad quality' ELSE reason END,
                   count(*) FROM readings WHERE reason IS NOT NULL OR quality='bad'
            GROUP BY 1,2,3
        """):
            col = columns[kind][series]
            about.append(
                [f"{kind} wide · S{series + 1}", None, names[col.run], col.metric, reason, count]
            )

    def save(self) -> Path:
        with NamedTemporaryFile(suffix=".xlsx", delete=False) as output:
            path = Path(output.name)
            try:
                with (
                    TemporaryDirectory() as directory,
                    Workbook(output, {"constant_memory": True, "tmpdir": directory}) as book,
                ):
                    self._write(book)
            except BaseException:
                path.unlink(missing_ok=True)
                raise
        return path
