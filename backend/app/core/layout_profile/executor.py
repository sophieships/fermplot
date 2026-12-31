"""Executing a layout profile over an export: every cell read, or the file refused."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from itertools import islice
from typing import Any

from app.core.elapsed import elapsed_hours, elapsed_origin, project_instant
from app.core.layout_profile.cells import (
    CellRejected,
    When,
    bare_unit,
    is_missing,
    moment,
)
from app.core.layout_profile.columns import TimeColumn, Timestamp, ValueColumn
from app.core.layout_profile.container import Table, read_table, require_one_series
from app.core.layout_profile.fingerprint import signature
from app.core.layout_profile.grammar import LayoutProfile, TableLayout, WorkbookContainer
from app.core.layout_profile.record_batch import RecordBatch, RecordBuffer
from app.core.layout_profile.refusal import (
    LAYOUT_IDENTIFIER_CHANGED,
    LAYOUT_SERIES_KEY_MISSING,
    LAYOUT_SEVERAL_SERIES,
    LAYOUT_TAG_MISSING,
    LayoutRefusal,
    bound_refusal,
    cell_refusal,
    echo,
)
from app.core.layout_profile.units import check_time_units, wide_units
from app.core.layout_profile.unread_rows import Unread
from app.core.layout_profile.workbook import SheetTable, read_sheet
from app.core.layout_profile.workbook_cells import Cell, cell_text, cell_time, cell_value
from app.core.parse_refusal_codes import (
    CLOCK_RESTART,
    DUPLICATE_TIMESTAMP_CODE,
    TIME_MISSING,
    TIME_NOT_NUMERIC,
)
from app.core.record_producers import OriginKind, ParseResult, RawRecord, stated_unit
from app.core.strict_timestamp import ParsedTimestamp

MAX_RECORDS = 2_000_000
FINITE_CONDITION = "finite"


class _Execution:
    """One pass over one file: its clocks, first values, row counts and records."""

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
        self.tag_position = next(iter(profile.positions("tag")), None)
        self.unit_position = next(iter(profile.positions("unit")), None)
        self.units = wide_units(profile, table, self.missing)
        self.buffer = RecordBuffer(table.header_index + 1)
        self.clocks: dict[object, tuple[int, str, float]] = {}
        self.first_at_instant: dict[tuple[str, datetime], int] = {}
        self.identifiers: dict[int, tuple[int, str]] = {}
        self.first_key: tuple[int, str] | None = None
        self.counts = {"rows_read": 0, "rows_excluded": 0, "rows_unread": 0, "blank_rows": 0}
        self.unread = Unread(profile.unread_rows, self.find, table.sample_row)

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
        """Account for every data row, or raise the refusal of the first one that does not fit."""
        self.buffer.batch = batch
        check_time_units(self.profile, self.table, self.times, self.missing)
        if self.profile.series is None:
            require_one_series(self.table.series_rows)
        labels = self.profile.labels()
        if self.profile.series is None and len(set(labels.values())) > 1:
            first, *rest = labels.items()
            second = next(item for item in rest if item[1] != first[1])
            raise LayoutRefusal(
                LAYOUT_SEVERAL_SERIES,
                f"Value column {second[0]} declares the series {echo(second[1])!r} after "
                f"{echo(first[1])!r}, and the profile selects none",
                {
                    "column": echo(self.find[second[0]]),
                    "column_position": second[0],
                    "value": echo(second[1]),
                    "first_value": echo(first[1]),
                },
            )
        for index, cells in self.table.rows(len(self.find), self.unselected):
            if cells is None:
                self.counts["blank_rows"] += 1
            elif self.unread.holds(index, cells):
                self.counts["rows_unread"] += 1
            elif self._selected(index, cells):
                self.counts["rows_read"] += 1
                self._read_row(index, cells)
            else:
                self.counts["rows_excluded"] += 1
        self.unread.require_texts()
        self.buffer.finish()

    def series_key(self, index: int, cells: Sequence[Cell]) -> str | None:
        """Return the row's series key, None without one, checking its identifier columns."""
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
        return text.strip()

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

    def _read_row(self, index: int, cells: Sequence[Cell]) -> None:
        tag = self._tag(index, cells) if self.long else None
        times: dict[int, When | None] = {}
        for position in self.times:
            cell = cells[position]
            text = cell_text(cell)
            if isinstance(cell, str) and is_missing(cell, self.missing):
                times[position] = None
                continue
            try:
                when = cell_time(
                    self._time_column(position).time,
                    cell,
                    decimal=self.profile.number.decimal,
                    zone=self.timezone,
                    row_number=index + 1,
                    column_name=self.find[position],
                )
            except CellRejected as exc:
                raise self._refuse(
                    exc.code, exc.rule, index, position, text, self._time_field(position)
                ) from exc
            times[position] = when
            if tag is None:
                self._advance(position, index, position, text, when)
            else:
                self._advance((position, tag), index, position, text, when, tag=echo(tag))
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

    def _advance(
        self, key: object, index: int, position: int, text: str, when: When, **extra: Any
    ) -> None:
        previous = self.clocks.get(key)
        moment_now = moment(when)
        if previous is not None and moment_now < previous[2]:
            previous_index, previous_text, _ = previous
            raise self._refuse(
                CLOCK_RESTART,
                f"is earlier than {echo(previous_text)!r} in row {previous_index + 1}",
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
        times: dict[int, When | None],
        tag: str | None,
    ) -> None:
        cell = cells[position]
        text = cell_text(cell)
        if isinstance(cell, str) and is_missing(cell, self.missing):
            if not cell.strip():
                return
            value = None
        else:
            try:
                value = cell_value(cell, self.profile.number.decimal)
            except CellRejected as exc:
                raise self._refuse(exc.code, exc.rule, index, position, text, "value") from exc
        time_position = self._value_column(position).time_column
        when = times[time_position]
        if when is None:
            raise self._refuse(
                TIME_MISSING,
                f"is missing for the reading in column {echo(self.find[position])!r}",
                index,
                time_position,
                cell_text(cells[time_position]),
                self._time_field(time_position),
                value_column=echo(self.find[position]),
            )
        name = self.find[position] if tag is None else tag
        if isinstance(when, ParsedTimestamp):
            first = self.first_at_instant.setdefault((name, when.utc), index)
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
        unit = self.units[position]
        if tag is not None and self.unit_position is not None:
            unit = self._unit(cell_text(cells[self.unit_position]))
        self.buffer.append(
            self._record(index, cells, position, time_position, when, name, unit, value)
        )

    def _record(
        self,
        index: int,
        cells: Sequence[Cell],
        position: int,
        time_position: int,
        when: When,
        name: str,
        unit: str | None,
        value: float | None,
    ) -> RawRecord:
        text = cell_text(cells[position])
        condition = FINITE_CONDITION
        if value is None:
            condition = "nan" if text.strip().casefold() in {"nan", "-nan"} else "invalid_lexical"
        record: RawRecord = {
            "row_index": index,
            "column_name": name,
            "column_position": position,
            "time_column_position": time_position,
            "coordinate_frame": "source_relative",
            "time_raw": cell_text(cells[time_position]),
            "time_hours": 0.0,
            "ts_utc": None,
            "value_raw": text,
            "value_numeric": value,
            "value_condition": condition,
            "unit_raw": stated_unit(unit),
            "raw_metadata": None,
            "channel_descriptor": {
                "header": self.find[position],
                "tag": name if self.long else None,
                "unit": unit,
                **self.table.descriptor(position),
            },
        }
        if isinstance(when, ParsedTimestamp):
            record["coordinate_frame"] = "absolute_utc"
            record["ts_utc"] = when.utc
            record["timestamp_timezone"] = when.timezone
            record["source_offset"] = when.source_offset
            record["raw_metadata"] = {
                "timestamp_timezone": when.timezone,
                "source_offset": when.source_offset,
            }
        else:
            record["time_hours"] = when
        return record

    def _projected(self, record: RawRecord, origin: datetime) -> datetime:
        try:
            return project_instant(record["time_hours"], origin)
        except OverflowError as exc:
            position = record["time_column_position"]
            raise self._refuse(
                TIME_NOT_NUMERIC,
                "is too many hours after the run's origin to name a date",
                record["row_index"],
                position,
                record["time_raw"],
                self._time_field(position),
            ) from exc

    def result(self, origin_ts_utc: datetime | None, origin_kind: OriginKind | None) -> ParseResult:
        """Place every record on the run's elapsed axis and report the file's accounting."""
        declared = origin_kind == "declared"
        instants = [
            record["ts_utc"] for record in self.buffer.records if record["ts_utc"] is not None
        ]
        origin = elapsed_origin(origin_ts_utc, instants, declared=declared)
        relative = not any(
            isinstance(self._time_column(position).time, Timestamp) for position in self.times
        )
        per_channel: dict[str, int] = {}
        for record in self.buffer.records:
            per_channel[record["column_name"]] = per_channel.get(record["column_name"], 0) + 1
            ts_utc = record["ts_utc"]
            if ts_utc is not None:
                record["time_hours"] = 0.0 if origin is None else elapsed_hours(ts_utc, origin)
            elif relative and declared and origin_ts_utc is not None:
                record["ts_utc"] = self._projected(record, origin_ts_utc)
                record["time_source"] = "projected"
                record["raw_metadata"] = {"time_source": "projected"}
        header_index = self.table.header_index
        preamble = (
            {"row": row + 1, "column": column, "text": echo(text)}
            for row, column, text in self.table.preamble(20)
            if text.strip()
        )
        return {
            "success": True,
            "raw_records": self.buffer.records,
            "metadata": {
                "total_rows": self.table.total_rows,
                "preamble_sample": list(islice(preamble, 20)),
                "first_column": self.table.left if isinstance(self.table, SheetTable) else 0,
                "original_columns": list(self.find),
                "layout_signature": signature(
                    self.profile, self.table.units, self.table.header_groups()
                ),
                "origin_provenance": "relative_frame" if relative else None,
                "origin_candidate_ts_utc": min(instants, default=None),
                "origin_ts_utc": origin,
                "accounting": {
                    "preamble_rows": header_index,
                    "header_row": header_index + 1,
                    "units_row": (
                        None
                        if self.table.units is None
                        else header_index + self.table.header_rows + 1
                    ),
                    **self.counts,
                    "unread_row_numbers": self.unread.rows,
                    "unread_sample": self.unread.shown,
                    "records_per_channel": self.buffer.counts or per_channel,
                    **self.table.accounting(),
                },
            },
        }


def read_file(data: bytes, profile: TableLayout) -> Table | SheetTable:
    """Return the table the profile's container finds in the file.

    Raises:
        LayoutRefusal: When the container's rules refuse the file.
    """
    container = profile.container
    if isinstance(container, WorkbookContainer):
        return read_sheet(data, profile, container)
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
    """Read all raw records or refuse the file, naming the rule and the cell.

    Args:
        data: File bytes.
        profile: Validated layout.
        timezone: IANA zone for naive timestamps.
        origin_ts_utc: Run origin, if known.
        origin_kind: Whether the origin was declared or derived.
        max_records: Maximum readings before refusal.
        batch: Consume successive record batches and return the records to keep at the end.
    """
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
