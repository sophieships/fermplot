"""Write typed worksheets from a disk-backed snapshot of the selected readings."""

import sqlite3
from collections.abc import Iterable
from datetime import UTC, datetime
from itertools import groupby
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from typing import Any

from xlsxwriter import Workbook

from app.kernel.refusals import Refusal, RefusalKind

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_ROWS = 1_048_576


class Sheet:
    def __init__(self, book: Workbook, title: str, headers: list[str], notices: list[str]) -> None:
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
                f"{self.title} reached Excel’s row limit. Data continues on {title}."
            )
        self.sheet = self.book.add_worksheet(title)
        self.sheet.freeze_panes(1, 0)
        for i, label in enumerate(self.headers):
            self.sheet.set_column(
                i, i, min(64, max(18, len(label) + 3, 28 if "UTC" in label else 0))
            )
            self.sheet.write_string(0, i, label, self.heading)
        self.row = 1

    def append(self, values: Iterable[Any]) -> None:
        if self.row == MAX_ROWS:
            self._start()
        for i, value in enumerate(values):
            if value is None:
                continue
            if isinstance(value, datetime):
                self.sheet.write_datetime(
                    self.row, i, value.astimezone(UTC).replace(tzinfo=None), self.date
                )
            elif isinstance(value, int | float):
                self.sheet.write_number(self.row, i, value)
            elif self.sheet.write_string(self.row, i, str(value)) != 0:
                raise Refusal(
                    RefusalKind.TOO_LARGE,
                    "excel_cell_limit",
                    message="A value exceeds Excel’s cell limit. Download CSV instead.",
                )
        self.row += 1


class ExcelData:
    """Spool readings before releasing the read transaction and sorting for both layouts."""

    def __init__(self, spool: sqlite3.Connection, version: str) -> None:
        self.spool = spool
        self.summary: list[dict[str, Any]] = []
        self.about: list[tuple[str, object]] = [
            ("fermPlot", version),
            (
                "Wide sheets",
                "Exact times only. Repeated readings occupy separate rows. No gaps filled.",
            ),
        ]
        self.events: list[tuple[Any, ...]] = []
        self.comparison: list[tuple[Any, ...]] = []
        self.clock = False
        spool.execute("""CREATE TABLE readings (
            kind, run, metric, unit, frame, hours, stamp, value, quality, source, reason, series
        )""")

    def add(self, rows: Iterable[tuple[Any, ...]]) -> None:
        self.spool.executemany("INSERT INTO readings VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)

    def _readings(self, book: Workbook, kind: str, names: list[str], notices: list[str]) -> None:
        axis = "Time (UTC)" if self.clock else "Time (h)"
        keys = ["Metric", "Unit", "Frame", axis, "Occurrence"]
        tidy = Sheet(
            book,
            f"{kind} tidy",
            [
                "Run",
                *keys,
                "Value",
                "Quality",
                "Sample or source row",
                "Unavailable reason",
                "Series",
                "Timestamp (UTC)",
            ],
            notices,
        )
        wide = Sheet(book, f"{kind} wide", [*keys, *names], notices)
        rows = self.spool.execute(
            """
            SELECT metric, unit, frame, CASE WHEN ? THEN stamp ELSE hours END AS coordinate,
                   run, value, quality, source, reason, series, stamp
            FROM readings WHERE kind=? ORDER BY metric, unit, frame, coordinate, run, rowid
        """,
            (self.clock, kind),
        )
        for key, group in groupby(rows, key=lambda row: row[:4]):
            metric, unit, frame, coordinate = key
            if self.clock and coordinate is not None:
                coordinate = datetime.fromisoformat(coordinate)
            pivot: list[list[object]] = []
            for run, points in groupby(group, key=lambda row: row[4]):
                for n, row in enumerate(points):
                    if n == len(pivot):
                        pivot.append([None] * len(names))
                    pivot[n][run] = row[5]
                    tidy.append(
                        [
                            names[run],
                            metric,
                            unit,
                            frame,
                            coordinate,
                            n + 1,
                            *row[5:10],
                            datetime.fromisoformat(row[10]) if row[10] else None,
                        ]
                    )
            for n, values in enumerate(pivot, 1):
                wide.append([metric, unit, frame, coordinate, n, *values])

    def _write(self, book: Workbook) -> None:
        notices: list[str] = []
        headers = list(dict.fromkeys(k for row in self.summary for k in row))
        summary = Sheet(book, "Summary", headers or ["Run"], notices)
        for row in self.summary:
            summary.append(row.get(key) for key in headers)
        names = [row["Run"] for row in self.summary]
        for kind in ("Online", "Offline"):
            self._readings(book, kind, names, notices)
        events = Sheet(
            book, "Events", ["Run", "Event", "Time (UTC)", "Description", "Kind"], notices
        )
        for event in self.events:
            events.append(event)
        if self.comparison:
            treatments = Sheet(
                book,
                "Treatments",
                ["Treatment", "Metric", "Unit", "Time (h)", "n", "Mean", "SD", "Min", "Max"],
                notices,
            )
            for point in self.comparison:
                treatments.append(point)
        about = Sheet(book, "About", ["Setting", "Value"], notices)
        about.sheet.set_column(0, 0, 36)
        about.sheet.set_column(1, 1, 100)
        for message in notices:
            about.append(["Continuation", message])
        for entry in self.about:
            about.append(entry)
        for kind, run, metric, reason, count in self.spool.execute("""
            SELECT kind, run, metric, reason, count(*) FROM readings
            WHERE reason IS NOT NULL GROUP BY kind, run, metric, reason
        """):
            about.append([f"{names[run]} — {kind} {metric}", f"{reason} ({count})"])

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
