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
    moment,
)
from app.core.layout_profile.columns import TimeColumn, Timestamp, ValueColumn
from app.core.layout_profile.container import Table, read_table, require_one_series
from app.core.layout_profile.fingerprint import signature
from app.core.layout_profile.grammar import LayoutProfile, TableLayout, WorkbookContainer
from app.core.layout_profile.joint_keys import joint_key
from app.core.layout_profile.record_batch import RecordBatch, RecordBuffer
from app.core.layout_profile.records import header_rows, place_records, raw_record, table_metadata
from app.core.layout_profile.refusal import (
    LAYOUT_CELL_ERROR,
    LAYOUT_FORMULA_UNCACHED,
    LAYOUT_IDENTIFIER_CHANGED,
    LAYOUT_SERIES_KEY_MISSING,
    LAYOUT_SEVERAL_SERIES,
    LAYOUT_TAG_MISSING,
    LayoutRefusal,
    bound_refusal,
    cell_refusal,
    echo,
)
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
    CLOCK_RESTART,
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
    ) -> None:
        self.profile = profile
        self.table = table
        self.timezone = timezone
        self.max_records = max_records
        self.find = profile.read_header()
        self.missing = frozenset(marker.casefold() for marker in profile.number.missing)
        self.long = profile.shape == "long"
        self.unselected = profile.outside_selection()
        unread = self.unselected.unread
        self.times = [index for index in profile.positions("time") if index not in unread]
        self.values = [index for index in profile.positions("value") if index not in unread]
        self.identifier_positions = profile.positions("identifier")
        self.key_position = next(iter(profile.positions("series_key")), None)
        self.keys = joint_key(profile.columns)
        self.tag_position = next(iter(profile.positions("tag")), None)
        self.unit_position = next(iter(profile.positions("unit")), None)
        self.units = wide_units(profile, table, self.missing)
        self.buffer = RecordBuffer(table.header_index + 1)
        self.percents = percent_fields(profile, table, self.missing)
        self.clocks: dict[object, tuple[int, str, float]] = {}
        self.first_at_instant: dict[str, tuple[datetime, int]] = {}
        self.identifiers: dict[int, tuple[int, str]] = {}
        self.first_key: tuple[int, str] | None = None
        self.counts = {"rows_read": 0, "rows_excluded": 0, "rows_unread": 0, "blank_rows": 0}
        self.marks = SourceMarks(profile.quality)
        self.omissions = Omissions()
        self.extra = {
            p: c.reason
            for p, c in enumerate(profile.columns)
            if c.role == "unread" and c.reason in EXTRA_REASONS
        }
        self.unread = Unread(profile.unread_rows, self.find, table.sample_row)

    def read_count(self) -> int:
        return self.buffer.count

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
        for index, cells in self.table.rows(len(self.find), self.unselected):
            if cells is None:
                self.counts["blank_rows"] += 1
            elif self.unread.holds(index, cells):
                self.counts["rows_unread"] += 1
            elif self._selected(index, cells):
                before, lost = self.read_count(), self.omissions.count
                if pairs:
                    cells = list(cells)
                    for day, clock in pairs.items():
                        cells[day] = join_clock(cell_text(cells[day]), cell_text(cells[clock]))
                self._read_row(index, cells)
                if self.read_count() > before:
                    self.omissions.kept_rows += 1
                elif self.omissions.count > lost:
                    self.omissions.lost_rows += 1
                    continue
                self.counts["rows_read"] += 1
            else:
                self.counts["rows_excluded"] += 1
        self.unread.require_texts()
        self.omissions.require_majority()

        self.buffer.finish()

    def series_key(self, index: int, cells: Sequence[Cell]) -> str | None:
        for position in self.identifier_positions:
            text = cell_text(cells[position])
            if is_missing(text, self.missing):
                continue
            first = self.identifiers.setdefault(position, (index, text.strip()))
            if first[1] != text.strip():
                raise self._refuse(
                    LAYOUT_IDENTIFIER_CHANGED,
                    f"differs from {echo(first[1])!r} in row {first[0] + 1}",
                    index,
                    position,
                    text,
                    "identifier",
                    first_row=first[0] + 1,
                    first_value=echo(first[1]),
                )
        if self.key_position is None:
            return None
        text = cell_text(cells[self.key_position])
        if is_missing(text, self.missing):
            raise self._refuse(
                LAYOUT_SERIES_KEY_MISSING,
                "is missing, so the row belongs to no series",
                index,
                self.key_position,
                text,
                "series_key",
            )
        return self.keys.read(index, cells, text.strip()) if self.keys else text.strip()

    def _selected(self, index: int, cells: Sequence[Cell]) -> bool:
        key = self.series_key(index, cells)
        if key is None:
            return True
        assert self.key_position is not None
        if self.profile.series is not None:
            return key == self.profile.series.select
        if self.first_key is None:
            self.first_key = (index, key)
        elif self.first_key[1] != key:
            raise self._refuse(
                LAYOUT_SEVERAL_SERIES,
                f"starts a second series after {echo(self.first_key[1])!r} in row "
                f"{self.first_key[0] + 1}, and the profile selects none",
                index,
                self.key_position,
                cell_text(cells[self.key_position]),
                "series_key",
                first_row=self.first_key[0] + 1,
                first_value=echo(self.first_key[1]),
            )
        return True

    def _fault(self, index: int, position: int, text: str, field: str) -> LayoutRefusal:
        if text.startswith("="):
            return self._refuse(
                LAYOUT_FORMULA_UNCACHED,
                "is a formula with no cached value",
                index,
                position,
                text,
                field,
            )
        return self._refuse(LAYOUT_CELL_ERROR, "is an Excel error", index, position, text, field)

    def _read_row(self, index: int, cells: Sequence[Cell]) -> None:
        tag = self._tag(index, cells) if self.long else None
        times: dict[int, When | LayoutRefusal | None] = {}
        for position in self.times:
            cell = cells[position]
            text = cell_text(cell)
            if self.table.flagged(index, position):
                times[position] = self._fault(index, position, text, self._time_field(position))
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
            times[position] = when
            if tag is None:
                self._advance(position, index, position, text, when)
            else:
                self._advance((position, tag), index, position, text, when, tag=echo(tag))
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
            if not self.marks.skip(index, position, cells):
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

    def _advance(
        self, key: object, index: int, position: int, text: str, when: When, **extra: Any
    ) -> None:
        previous = self.clocks.get(key)
        moment_now = moment(when)
        if previous is not None and moment_now < previous[2]:
            previous_index, previous_text, _ = previous
            where = f"row {previous_index + 1}"
            if self.profile.header.across is not None:
                where = self.table.where(previous_index, position)["cell"]
            raise self._refuse(
                CLOCK_RESTART,
                f"is earlier than {echo(previous_text)!r} in {where}",
                index,
                position,
                text,
                self._time_field(position),
                previous_row=previous_index + 1,
                previous_value=echo(previous_text),
                **extra,
            )
        self.clocks[key] = (index, text, moment_now)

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
        time_position = self._value_column(position).time_column
        when = times[time_position]
        time_text = cell_text(cells[time_position])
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
        if self.table.flagged(index, position):
            when = self._fault(index, position, text, "value")
        if isinstance(when, LayoutRefusal):
            self.omissions.add(
                when, name, text, position, self.table.where(index, position), time_text
            )
            return
        unit = self.units[position]
        if tag is not None and self.unit_position is not None:
            unit = self._unit(cell_text(cells[self.unit_position]))
        if isinstance(cell, str) and is_missing(cell, self.missing):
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
                    return
                value = None
        if isinstance(when, ParsedTimestamp):
            previous = self.first_at_instant.get(name)
            first = previous[1] if previous is not None and previous[0] == when.utc else index
            self.first_at_instant[name] = (when.utc, first)
            context = {}
            if isinstance(self.table, SheetTable):
                context = self.table.timestamp_context(index, time_position, first)
            if first != index:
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
                    **self.omissions.accounting(),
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
    batch: RecordBatch | None = None,
) -> ParseResult:
    """Read the selection and account for lost readings."""
    try:
        execution = _Execution(profile, read_file(data, profile), timezone, max_records)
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
