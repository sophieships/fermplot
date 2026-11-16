"""Executing a layout profile over an export: every cell read, or the file refused."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from app.core.elapsed import elapsed_hours, elapsed_origin, project_instant
from app.core.layout_profile.cells import (
    CellRejected,
    When,
    bare_unit,
    is_missing,
    moment,
    trailing_unit,
)
from app.core.layout_profile.container import Table, read_table
from app.core.layout_profile.fingerprint import signature
from app.core.layout_profile.grammar import (
    Elapsed,
    ElapsedHms,
    LayoutProfile,
    TimeColumn,
    ValueColumn,
    WorkbookContainer,
)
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
from app.core.layout_profile.workbook import SheetTable, read_sheet
from app.core.layout_profile.workbook_cells import Cell, cell_text, cell_time, cell_value
from app.core.parse_refusal_codes import (
    CLOCK_RESTART,
    DUPLICATE_TIMESTAMP_CODE,
    TIME_MISSING,
    TIME_NOT_NUMERIC,
)
from app.core.record_producers import OriginKind, ParseResult, RawRecord
from app.core.strict_timestamp import ParsedTimestamp

MAX_RECORDS = 2_000_000
UNIT_RAW_LIMIT = 50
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
        self.find = profile.header.find
        self.missing = frozenset(marker.casefold() for marker in profile.number.missing)
        self.long = profile.shape == "long"
        unselected = profile.outside_selection()
        self.times = [index for index in profile.positions("time") if index not in unselected]
        self.values = [index for index in profile.positions("value") if index not in unselected]
        self.identifier_positions = profile.positions("identifier")
        self.key_position = next(iter(profile.positions("series_key")), None)
        self.tag_position = next(iter(profile.positions("tag")), None)
        self.unit_position = next(iter(profile.positions("unit")), None)
        self.units = [self._wide_unit(position) for position in range(len(self.find))]
        self.records: list[RawRecord] = []
        self.clocks: dict[object, tuple[int, str, float]] = {}
        self.first_at_instant: dict[tuple[str, datetime], int] = {}
        self.identifiers: dict[int, tuple[int, str]] = {}
        self.first_key: tuple[int, str] | None = None
        self.counts = {"rows_read": 0, "rows_excluded": 0, "blank_rows": 0}

    def _value_column(self, position: int) -> ValueColumn:
        column = self.profile.columns[position]
        assert isinstance(column, ValueColumn)
        return column

    def _time_column(self, position: int) -> TimeColumn:
        column = self.profile.columns[position]
        assert isinstance(column, TimeColumn)
        return column

    def _wide_unit(self, position: int) -> str | None:
        if self.profile.units == "in_header":
            return trailing_unit(self.find[position]) or self.table.group_unit(position)
        if self.profile.units == "row_below_header" and self.table.units is not None:
            return self._unit(self.table.units[position])
        return None

    def _unit(self, text: str) -> str | None:
        return None if is_missing(text, self.missing) else bare_unit(text)

    def _time_field(self, position: int) -> str:
        encoding = self._time_column(position).time
        return "time_hours" if isinstance(encoding, Elapsed | ElapsedHms) else "timestamp"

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

    def run(self) -> None:
        """Account for every data row, or raise the refusal of the first one that does not fit."""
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
        for index, cells in self.table.rows(len(self.find)):
            if cells is None:
                self.counts["blank_rows"] += 1
            elif self._selected(index, cells):
                self.counts["rows_read"] += 1
                self._read_row(index, cells)
            else:
                self.counts["rows_excluded"] += 1

    def series(self) -> list[tuple[str, int]]:
        """Return each series in file order with its row count, refusing a row as ``run`` does.

        A series key counts the rows that name it; a label counts the rows in which any of
        its value columns holds content.
        """
        labels = self.profile.labels()
        counts = dict.fromkeys(labels.values(), 0)
        for index, cells in self.table.rows(len(self.find)):
            if cells is None:
                continue
            key = self._key(index, cells)
            if key is not None:
                counts[key] = counts.get(key, 0) + 1
            filled = {
                label
                for position, label in labels.items()
                if not is_missing(cell_text(cells[position]), self.missing)
            }
            for label in filled:
                counts[label] += 1
        return list(counts.items())

    def _key(self, index: int, cells: Sequence[Cell]) -> str | None:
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
        key = self._key(index, cells)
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
            return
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
                )
        if len(self.records) >= self.max_records:
            raise bound_refusal("records", self.max_records, len(self.records) + 1, row=index + 1)
        unit = self.units[position]
        if tag is not None and self.unit_position is not None:
            unit = self._unit(cell_text(cells[self.unit_position]))
        self.records.append(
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
        value: float,
    ) -> RawRecord:
        record: RawRecord = {
            "row_index": index,
            "column_name": name,
            "column_position": position,
            "time_column_position": time_position,
            "coordinate_frame": "source_relative",
            "time_raw": cell_text(cells[time_position]),
            "time_hours": 0.0,
            "ts_utc": None,
            "value_raw": cell_text(cells[position]),
            "value_numeric": value,
            "value_condition": FINITE_CONDITION,
            "unit_raw": unit[:UNIT_RAW_LIMIT] if unit else None,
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
        instants = [record["ts_utc"] for record in self.records if record["ts_utc"] is not None]
        origin = elapsed_origin(origin_ts_utc, instants, declared=declared)
        relative = all(
            isinstance(self._time_column(position).time, Elapsed | ElapsedHms)
            for position in self.times
        )
        per_channel: dict[str, int] = {}
        for record in self.records:
            per_channel[record["column_name"]] = per_channel.get(record["column_name"], 0) + 1
            ts_utc = record["ts_utc"]
            if ts_utc is not None:
                record["time_hours"] = 0.0 if origin is None else elapsed_hours(ts_utc, origin)
            elif relative and declared and origin_ts_utc is not None:
                record["ts_utc"] = self._projected(record, origin_ts_utc)
                record["time_source"] = "projected"
                record["raw_metadata"] = {"time_source": "projected"}
        header_index = self.table.header_index
        return {
            "success": True,
            "raw_records": self.records,
            "metadata": {
                "total_rows": self.table.total_rows,
                "original_columns": list(self.find),
                "layout_signature": signature(self.profile, self.table.units),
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
                    "records_per_channel": per_channel,
                    **self.table.accounting(),
                },
            },
        }


def read_file(data: bytes, profile: LayoutProfile) -> Table | SheetTable:
    """Return the table the profile's container finds in the file.

    Raises:
        LayoutRefusal: When the container's rules refuse the file.
    """
    container = profile.container
    if isinstance(container, WorkbookContainer):
        return read_sheet(data, profile, container)
    return read_table(data, profile, container)


def list_series(data: bytes, profile: LayoutProfile) -> list[tuple[str, int]]:
    """Return the series a file holds under a profile that selects none, with their row counts.

    The container's rules, the identifier columns and the series key are checked over every
    row, as the executor checks them; no time or value cell is read.

    Raises:
        LayoutRefusal: When the file, or a row's identifier or series key, is refused.
    """
    return _Execution(profile, read_file(data, profile), None).series()


def execute(
    data: bytes,
    profile: LayoutProfile,
    *,
    timezone: str | None,
    origin_ts_utc: datetime | None = None,
    origin_kind: OriginKind | None = None,
    max_records: int = MAX_RECORDS,
) -> ParseResult:
    """Read an export under a layout profile into raw records, or refuse it whole.

    Args:
        data: The file's bytes.
        profile: The validated layout profile.
        timezone: The upload's IANA zone, which places naive timestamps.
        origin_ts_utc: The run's origin, if one is known.
        origin_kind: Whether that origin was declared or derived.
        max_records: The most records the file may yield before it is refused.

    Returns:
        A successful result with a record for every finite value cell, or a failure whose
        ``error_code`` names the rule and whose ``error_context`` names the cell.
    """
    try:
        execution = _Execution(profile, read_file(data, profile), timezone, max_records)
        execution.run()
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
