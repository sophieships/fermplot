"""Execute a reviewed layout and account for readings that cannot be placed."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from app.core.elapsed import elapsed_origin
from app.core.layout_profile.across import read_across
from app.core.layout_profile.cells import (
    CellRejected,
    When,
    bare_unit,
    clock_zone,
    is_missing,
    join_clock,
)
from app.core.layout_profile.clock_review import RecordingClock
from app.core.layout_profile.columns import TimeColumn, Timestamp, ValueColumn
from app.core.layout_profile.container import Table, read_table, require_one_series
from app.core.layout_profile.fingerprint import signature
from app.core.layout_profile.grammar import LayoutProfile, TableLayout, WorkbookContainer
from app.core.layout_profile.joint_keys import RowSelection
from app.core.layout_profile.record_batch import RecordBatch, RecordBuffer
from app.core.layout_profile.records import (
    SampleLabels,
    header_rows,
    place_records,
    raw_record,
    table_metadata,
)
from app.core.layout_profile.refusal import (
    LAYOUT_TAG_MISSING,
    LayoutRefusal,
    bound_refusal,
    cell_refusal,
    echo,
)
from app.core.layout_profile.sample_groups import review_rows
from app.core.layout_profile.series import require_one_label
from app.core.layout_profile.source_quality import SourceMarks
from app.core.layout_profile.units import check_time_units, wide_units
from app.core.layout_profile.unread_rows import Omissions, Unread
from app.core.layout_profile.value_formats import EXTRA_REASONS, percent_fields
from app.core.layout_profile.workbook import SheetTable, read_sheet
from app.core.layout_profile.workbook_cells import (
    Cell,
    cell_text,
    cell_time,
    check_epoch,
    measurement,
)
from app.core.parse_refusal_codes import (
    DUPLICATE_TIMESTAMP_CODE,
    TIME_MISSING,
)
from app.core.record_producers import OriginKind, ParseResult
from app.core.strict_timestamp import TIMESTAMP_FORMAT_INVALID, ParsedTimestamp

MAX_RECORDS = 2_000_000


class _Execution:
    def __init__(
        self,
        profile: LayoutProfile,
        table: Table | SheetTable,
        timezone: str | None,
        max_records: int = MAX_RECORDS,
        recording: RecordingClock | None = None,
    ) -> None:
        self.profile = profile
        self.table = table
        self.timezone = timezone
        self.max_records = max_records
        self.recording = recording
        self.find = profile.read_header()
        self.missing = frozenset(marker.casefold() for marker in profile.number.missing)
        self.long = profile.shape == "long"
        self.unselected = profile.outside_selection()
        unread = self.unselected.unread
        self.times = [index for index in profile.positions("time") if index not in unread]
        self.values = [index for index in profile.positions("value") if index not in unread]
        self.selection = RowSelection(profile, self.missing, self._refuse)
        self.tag_position = next(iter(profile.positions("tag")), None)
        self.unit_position = next(iter(profile.positions("unit")), None)
        self.units = wide_units(profile, table, self.missing)
        self.buffer = RecordBuffer(table.header_index + 1)
        self.percents = percent_fields(profile, table, self.missing)
        self.first_at_instant: dict[str, tuple[datetime, int]] = {}
        self.counts = {"rows_read": 0, "rows_excluded": 0, "rows_unread": 0, "blank_rows": 0}
        self.marks = SourceMarks(profile.quality)
        self.kept_number = False
        self.excluded_reading = False
        self.omissions = Omissions()
        self.extra = {
            p: c.reason
            for p, c in enumerate(profile.columns)
            if c.role == "unread" and c.reason in EXTRA_REASONS
        }
        self.samples = SampleLabels(profile, table)
        self.unread = Unread(profile.unread_rows, self.find, table.sample_row)

    def read_count(self) -> int:
        return self.buffer.count - self.omissions.invalid_values

    def _value_column(self, position: int) -> ValueColumn:
        column = self.profile.columns[position]
        assert isinstance(column, ValueColumn)
        return column

    def _time_column(self, position: int) -> TimeColumn:
        column = self.profile.columns[position]
        assert isinstance(column, TimeColumn)
        return column

    def _unit(self, text: str) -> str | None:
        return None if is_missing(text, self.missing) else bare_unit(text)

    def _time_field(self, position: int) -> str:
        encoding = self._time_column(position).time
        return "timestamp" if isinstance(encoding, Timestamp) else "time_hours"

    def _refuse(
        self, code: str, rule: str, index: int, position: int, text: str, field: str, **extra: Any
    ) -> LayoutRefusal:
        return cell_refusal(
            code,
            rule,
            row_index=index,
            column=self.find[position],
            column_position=position,
            field=field,
            text=text,
            **self.table.where(index, position),
            **extra,
        )

    def unread_row(self, index: int, cells: Sequence[Cell]) -> bool:
        self.selection.advance(index, cells)
        return self.unread.holds(index, cells)

    def run(self, batch: RecordBatch | None = None) -> None:
        self.buffer.batch = batch
        if batch is not None:
            self.omissions.offset = batch.omission_offset
        check_time_units(self.profile, self.table, self.times, self.missing)
        if self.profile.series is None:
            require_one_series(self.table.series_rows)
        require_one_label(self.profile)
        pairs = {
            p: encoding.clock_column
            for p in self.times
            if isinstance(encoding := self._time_column(p).time, Timestamp)
            and encoding.clock_column is not None
        }
        reviewed = review_rows(self.profile, self.table, self.omissions)
        for index, cells in self.table.rows(len(self.find), self.unselected):
            if cells is None:
                self.counts["blank_rows"] += 1
            elif self.unread_row(index, cells):
                clock = self.times[0] if len(self.times) == 1 else None
                time = cell_text(cells[clock]) if clock is not None and clock < len(cells) else ""
                for p, label in self.unread.matches:
                    self._exclude(
                        index, p, label, "excluded by row label", self.find[p], time, field="label"
                    )
                self.counts["rows_unread"] += 1
            elif (cells := reviewed.remaining(index, cells)) is None:
                self.counts["rows_unread"] += 1
            elif self.selection.selected(index, cells):
                before, lost = self.read_count(), self.omissions.count
                if pairs:
                    cells = list(cells)
                    for day, clock in pairs.items():
                        cells[day] = join_clock(cell_text(cells[day]), cell_text(cells[clock]))
                self._read_row(index, cells)
                if self.read_count() > before:
                    if batch is None:
                        self.samples.remember(index, cells, self.missing)
                    self.omissions.kept_rows += 1
                elif self.omissions.count > lost:
                    self.omissions.lost_rows += 1
                    continue
                self.counts["rows_read"] += 1
            else:
                self.counts["rows_excluded"] += 1
        self.unread.require_texts()
        self.omissions.require_majority()

        if self.profile.target == "timeseries" and (
            not self.read_count()
            and self.omissions.groups
            or self.excluded_reading
            and not self.kept_number
        ):
            raise LayoutRefusal(
                "no_rows_parsed",
                "No readings remain. Check the row labels and quality codes.",
                {"reason": "no_readings"},
            )
        self.buffer.finish()

    def _exclude(
        self,
        index: int,
        p: int,
        text: str,
        reason: str,
        name: str,
        time: str,
        *,
        field: str = "value",
    ) -> None:
        self.omissions.record(
            ("source_excluded", reason),
            index + 1,
            name,
            text,
            p,
            self.table.where(index, p),
            time,
            label=field == "label",
        )

    def _read_row(self, index: int, cells: Sequence[Cell]) -> None:
        tag = self._tag(index, cells) if self.long else None
        times: dict[int, When | LayoutRefusal | None] = {}
        for position in self.times:
            cell = cells[position]
            text = cell_text(cell)
            if self.table.flagged(index, position):
                times[position] = self.omissions.fault(
                    self._refuse, index, position, text, self._time_field(position)
                )
                continue
            if isinstance(cell, str) and is_missing(cell, self.missing):
                times[position] = None
                continue
            try:
                when = cell_time(
                    self._time_column(position).time,
                    cell,
                    decimal=self.profile.number.decimal,
                    grouping=self.profile.number.grouping,
                    zone=clock_zone(self._time_column(position).time, self.find, self.timezone),
                    row_number=index + 1,
                    column_name=self.find[position],
                )
            except CellRejected as exc:
                error = self._refuse(
                    exc.code, exc.rule, index, position, text, self._time_field(position)
                )
                if exc.code.startswith("timestamp_") and exc.code != TIMESTAMP_FORMAT_INVALID:
                    raise error from exc
                times[position] = error
                continue
            if self.recording is not None and isinstance(when, ParsedTimestamp):
                when = self.recording.place(when, index + 1, position, tag)
            times[position] = when
            self.omissions.advance(
                index,
                position,
                text,
                when,
                tag,
                self._time_field(position),
                self._refuse,
                self.table.where if self.profile.header.across is not None else None,
            )
        for p, reason in self.extra.items():
            if (text := cell_text(cells[p])).strip():
                error = self._refuse(
                    "value_not_numeric",
                    EXTRA_REASONS[reason],
                    index,
                    p,
                    text,
                    "value",
                )
                self.omissions.add(error, self.find[p], text, p, self.table.where(index, p), "")
        for position in self.values:
            self._read_value(index, cells, position, times, tag)

    def _tag(self, index: int, cells: Sequence[Cell]) -> str:
        assert self.tag_position is not None
        text = cell_text(cells[self.tag_position])
        if is_missing(text, self.missing):
            raise self._refuse(
                LAYOUT_TAG_MISSING,
                "is missing, so the row names no channel",
                index,
                self.tag_position,
                text,
                "tag",
            )
        return text.strip()

    def _read_value(
        self,
        index: int,
        cells: Sequence[Cell],
        position: int,
        times: dict[int, When | LayoutRefusal | None],
        tag: str | None,
    ) -> None:
        cell = cells[position]
        text = cell_text(cell)
        if not text.strip():
            return
        name = self.find[position] if tag is None else tag
        self.omissions.reported.add(name)
        time_position = self._value_column(position).time_column
        when = times[time_position]
        time_text = cell_text(cells[time_position])
        if (reason := self.marks.exclusion(index, position, cells)) is not None:
            self.excluded_reading = True
            self._exclude(index, position, text, reason, name, time_text)
            return
        if when is None:
            when = self._refuse(
                TIME_MISSING,
                "is missing a time",
                index,
                time_position,
                time_text,
                self._time_field(time_position),
                value_column=echo(self.find[position]),
            )
        if isinstance(when, LayoutRefusal):
            clock = time_position if tag is None else (time_position, tag)
            self.omissions.missing_time(name, clock)
            if self.table.flagged(index, position):
                when = self.omissions.fault(self._refuse, index, position, text, "value")
            self.omissions.add(
                when, name, text, position, self.table.where(index, position), time_text
            )
            return
        unit = self.units[position]
        if tag is not None and self.unit_position is not None:
            unit = self._unit(cell_text(cells[self.unit_position]))
        if self.table.flagged(index, position):
            error = self.omissions.fault(self._refuse, index, position, text, "value")
            self.omissions.add(
                error, name, text, position, self.table.where(index, position), time_text
            )
            self.omissions.invalid_values += 1
            value = None
        elif isinstance(cell, str) and is_missing(cell, self.missing):
            if text.strip().casefold() in self.missing:
                self._exclude(index, position, text, "declared missing code", name, time_text)
            value = None
        else:
            try:
                value, unit = measurement(
                    cell,
                    self.profile.number.decimal,
                    unit,
                    grouping=self.profile.number.grouping,
                    percent_column=(position, tag or "") in self.percents
                    and unit in (None, "%", "pct", "percent"),
                )
            except CellRejected as exc:
                error = self._refuse(exc.code, exc.rule, index, position, text, "value")
                self.omissions.add(
                    error, name, text, position, self.table.where(index, position), time_text
                )
                if exc.code not in {"not_detected", "below_detection", "above_detection"}:
                    self.omissions.invalid_values += 1
                value = None
        if value is not None:
            self.omissions.numeric.add(name)
        if isinstance(when, ParsedTimestamp):
            previous = self.first_at_instant.get(name)
            first = previous[1] if previous is not None and previous[0] == when.utc else index
            self.first_at_instant[name] = (when.utc, first)
            context = {}
            if isinstance(self.table, SheetTable):
                context = self.table.timestamp_context(index, time_position, first)
            if first != index and context.get("excel_rounding") is True:
                raise self._refuse(
                    DUPLICATE_TIMESTAMP_CODE,
                    f"is a second reading of {echo(name)!r} at {when.utc.isoformat()}, "
                    f"after row {first + 1}",
                    index,
                    position,
                    text,
                    "value",
                    channel=echo(name),
                    ts_utc=when.utc.isoformat(),
                    previous_row=first + 1,
                    **context,
                )
        count = self.buffer.count
        if count >= self.max_records:
            raise bound_refusal("records", self.max_records, count + 1, row=index + 1)
        record = raw_record(
            self.profile,
            self.table,
            index,
            cells,
            position,
            time_position,
            when,
            name,
            unit,
            value,
        )
        if self.marks.suspect:
            record["raw_metadata"] = {**(record["raw_metadata"] or {}), "questionable": True}
        self.kept_number |= value is not None
        self.buffer.append(record)

    def result(self, origin_ts_utc: datetime | None, origin_kind: OriginKind | None) -> ParseResult:
        declared = origin_kind == "declared"
        instants = [
            record["ts_utc"] for record in self.buffer.records if record["ts_utc"] is not None
        ]
        origin = elapsed_origin(origin_ts_utc, instants, declared=declared)
        relative = not any(
            isinstance(self._time_column(position).time, Timestamp) for position in self.times
        )
        per_channel = place_records(
            self.buffer.records, self.table, self.find, origin, relative and declared
        )
        return {
            "success": True,
            "raw_records": self.buffer.records,
            "metadata": {
                **table_metadata(self.table),
                "original_columns": list(self.find),
                "layout_signature": signature(
                    self.profile, self.table.units, self.table.header_groups()
                ),
                "origin_provenance": "relative_frame" if relative else None,
                "origin_candidate_ts_utc": min(instants, default=None),
                "origin_ts_utc": origin,
                "accounting": {
                    **header_rows(self.table),
                    **self.counts,
                    **({"sample_codes": self.samples.codes} if self.samples.codes else {}),
                    **self.omissions.accounting(),
                    **(
                        {"gap_intervals": bounds} if (bounds := self.omissions.gaps(origin)) else {}
                    ),
                    **(self.recording.report if self.recording is not None else {}),
                    "unread_row_numbers": self.unread.rows,
                    "unread_sample": self.unread.shown,
                    "records_per_channel": self.buffer.counts or per_channel,
                    **self.table.accounting(),
                    **self.marks.accounting(),
                },
            },
        }


def read_file(data: bytes, profile: TableLayout) -> Table | SheetTable:
    """Read the selected table with physical cell coordinates."""
    if profile.header.across is not None:
        return read_across(data, profile)
    container = profile.container
    if isinstance(container, WorkbookContainer):
        sheet = read_sheet(data, profile, container)
        check_epoch(profile, sheet.parts.date1904, container.sheet)
        return sheet
    return read_table(data, profile, container)


def execute(
    data: bytes,
    profile: LayoutProfile,
    *,
    timezone: str | None,
    origin_ts_utc: datetime | None = None,
    origin_kind: OriginKind | None = None,
    max_records: int = MAX_RECORDS,
    uploaded_at: datetime | None = None,
    batch: RecordBatch | None = None,
) -> ParseResult:
    """Read the selection and account for lost readings."""
    try:
        recording = RecordingClock(data, profile.clock_review, uploaded_at, timezone)
        execution = _Execution(profile, read_file(data, profile), timezone, max_records, recording)
        execution.run(batch)
        return execution.result(origin_ts_utc, origin_kind)
    except LayoutRefusal as exc:
        return {
            "success": False,
            "error": str(exc),
            "error_code": exc.code,
            "error_context": exc.context,
            "raw_records": [],
            "metadata": {},
        }
