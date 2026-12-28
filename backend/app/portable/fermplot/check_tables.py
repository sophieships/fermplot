"""Local summaries for plain time-series and assay exports."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime

from pydantic import ValidationError

from app.core import layout_profile as lp
from app.core.assay_rows import (
    ASSAY_REPEAT_FIELDS,
    AssayCSVError,
    read_repeat_label,
    read_repeat_ordinal,
)
from app.core.numeric_cells import read_cell
from app.core.source_interpretation import current_interpretation
from app.core.strict_timestamp import TimestampParseError, parse_timestamp


@dataclass
class Summary:
    kind: str
    profile: str | None
    channels: dict[tuple[str, str | None], None] = field(default_factory=dict)
    hours: tuple[float, float] | None = None
    utc: tuple[str, str] | None = None

    def record(
        self, name: str, unit: str | None, hours: float | None, instant: datetime | None
    ) -> None:
        self.channels[name, unit] = None
        if instant is not None:
            stamp = instant.isoformat()
            low, high = self.utc or (stamp, stamp)
            self.utc = min(low, stamp), max(high, stamp)
        elif hours is not None:
            start, end = self.hours or (hours, hours)
            self.hours = min(start, hours), max(end, hours)

    def report(self, rows: int) -> dict[str, object]:
        if not self.channels:
            return {"status": "preview", "rows": rows, "questions": ["no_readings"]}
        return {
            "status": "read",
            "kind": self.kind,
            "profile": self.profile,
            "rows": rows,
            "channels": [{"name": name, "unit": unit} for name, unit in self.channels],
            "time_range": {"hours": self.hours, "utc": self.utc},
        }


def plain_timeseries(table: lp.Sheet) -> lp.LayoutProfile | None:
    """Bind standard clocks before inference can classify a malformed value column as text."""
    columns: list[lp.Column] = []
    clock = -1
    for index, header in enumerate(table.header):
        if re.fullmatch(r"time\s*\(h\)", header, re.IGNORECASE):
            clock = index
            columns.append(lp.TimeColumn(role="time", time=lp.Elapsed(kind="elapsed", unit="h")))
        elif header.casefold() == "timestamp":
            clock = index
            stamp = lp.Timestamp(kind="timestamp", format="iso8601")
            columns.append(lp.TimeColumn(role="time", time=stamp))
        elif not header.strip():
            columns.append(lp.UnreadColumn(role="unread", reason="other"))
        elif clock >= 0:
            columns.append(lp.ValueColumn(role="value", time_column=clock))
        else:
            return None
    try:
        return lp.LayoutProfile(
            grammar_version=1,
            target="timeseries",
            container=table.container,
            header=lp.Header(find=table.header),
            shape="wide",
            units="row_below_header" if bool(table.units) else "in_header",
            number=lp.NumberFormat(decimal="."),
            columns=tuple(columns),
        )
    except ValidationError:
        return None


def plain_assay(table: lp.Sheet) -> dict[str, object]:
    """Check the assay's result cells and time anchors without a metric catalogue."""
    fields = [header.casefold() for header in table.header]
    required = ("sample_code", "analyte", "unit", "value")
    times = ("sample_time_hours", "sample_timestamp")
    if not table.rows or not set(required).issubset(fields) or set(times).isdisjoint(fields):
        raise AssayCSVError("Missing assay columns or rows")
    if "" in fields:
        raise AssayCSVError("Empty assay column", code="assay_header_empty")
    if len(set(fields)) != len(fields):
        raise AssayCSVError("Duplicate assay column", code="assay_header_duplicate")
    summary = Summary("assay", None)
    interpretation = current_interpretation("assay", "UTC")
    seen = set()
    for index, cells in table.rows:
        row = dict(zip(fields, (cell.strip() for cell in cells), strict=True))

        def invalid(
            column: str, code: str = "assay_csv_invalid", number: int = index + 1
        ) -> AssayCSVError:
            return AssayCSVError(
                "Invalid assay cell",
                code=code,
                context={"row": number, "column": column, "column_position": fields.index(column)},
            )

        for name in required:
            if not row[name]:
                raise invalid(name)
        if read_cell(row["value"])[1] is None:
            raise invalid("value")
        hours = None
        if raw := row.get("sample_time_hours", ""):
            _, hours = read_cell(raw)
            if hours is None:
                raise invalid("sample_time_hours")
        instant = None
        if raw := row.get("sample_timestamp", ""):
            try:
                instant = parse_timestamp(
                    raw, interpretation, row_number=index + 1, column_name="sample_timestamp"
                ).utc
            except TimestampParseError as error:
                raise invalid("sample_timestamp", error.code) from error
        if hours is None and instant is None:
            raise invalid(next(name for name in times if name in fields))
        repeats = []
        for name in ASSAY_REPEAT_FIELDS:
            parse = read_repeat_ordinal if name == "repeat" else read_repeat_label
            try:
                repeats.append(parse(row.get(name, "")))
            except ValueError as error:
                raise invalid(name) from error
        key = row["sample_code"], row["analyte"], *repeats
        if key in seen:
            raise AssayCSVError(
                "Repeated result", code="assay_duplicate_result", context={"row": index + 1}
            )
        seen.add(key)
        summary.record(row["analyte"], row["unit"], hours, instant)
    return summary.report(len(table.rows))
