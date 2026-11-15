"""Executing a layout profile over a delimited export: every cell read, or the file refused."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.core.elapsed import elapsed_hours, elapsed_origin, project_instant
from app.core.layout_profile.cells import (
    CellRejected,
    When,
    bare_unit,
    is_missing,
    moment,
    read_time,
    read_value,
    trailing_unit,
)
from app.core.layout_profile.container import Table, read_table
from app.core.layout_profile.grammar import (
    Elapsed,
    ElapsedHms,
    LayoutProfile,
    TimeColumn,
    ValueColumn,
)
from app.core.layout_profile.refusal import (
    CLOCK_RESTART,
    DUPLICATE_TIMESTAMP,
    LAYOUT_IDENTIFIER_CHANGED,
    LAYOUT_SERIES_KEY_MISSING,
    LAYOUT_SERIES_NOT_FOUND,
    LAYOUT_SEVERAL_SERIES,
    LAYOUT_TAG_MISSING,
    LAYOUT_UNIT_CHANGED,
    TIME_MISSING,
    LayoutRefusal,
    bound_refusal,
    cell_refusal,
    echo,
)
from app.core.record_producers import OriginKind, ParseResult, RawRecord
from app.core.strict_timestamp import ParsedTimestamp

MAX_RECORDS = 2_000_000
UNIT_RAW_LIMIT = 50
REPORTED_SERIES_LIMIT = 20
FINITE_CONDITION = "finite"


class _Execution:
    """One pass over one file: its clocks, first values, row counts and records."""

    def __init__(self, profile: LayoutProfile, table: Table, timezone: str | None) -> None:
        self.profile = profile
        self.table = table
        self.timezone = timezone
        self.find = profile.header.find
        self.missing = frozenset(marker.casefold() for marker in profile.number.missing)
        self.long = profile.shape == "long"
        self.times = profile.positions("time")
        self.values = profile.positions("value")
        self.identifier_positions = profile.positions("identifier")
        self.key_position = next(iter(profile.positions("series_key")), None)
        self.tag_position = next(iter(profile.positions("tag")), None)
        self.unit_position = next(iter(profile.positions("unit")), None)
        self.tag_clocked = {self._value_column(self.values[0]).time_column} if self.long else set()
        self.units = [self._wide_unit(position) for position in range(len(self.find))]
        self.records: list[RawRecord] = []
        self.clocks: dict[object, tuple[int, str, float]] = {}
        self.first_at_instant: dict[tuple[str, datetime], int] = {}
        self.identifiers: dict[int, tuple[int, str]] = {}
        self.first_key: tuple[int, str] | None = None
        self.keys_seen: set[str] = set()
        self.channel_units: dict[str, str | None] = {}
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
            return trailing_unit(self.find[position])
        if self.profile.units == "row_below_header" and self.table.units is not None:
            return bare_unit(self.table.units[position])
        return None

    def _time_field(self, position: int) -> str:
        encoding = self._time_column(position).time
        return "elapsed_time" if isinstance(encoding, Elapsed | ElapsedHms) else "timestamp"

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
            **extra,
        )

    def run(self) -> None:
        """Account for every data row, or raise the refusal of the first one that does not fit."""
        for index, cells in self.table.rows(len(self.find)):
            if cells is None:
                self.counts["blank_rows"] += 1
            elif self._selected(index, cells):
                self.counts["rows_read"] += 1
                self._read_row(index, cells)
            else:
                self.counts["rows_excluded"] += 1
        series = self.profile.series
        if series is not None and self.counts["rows_read"] == 0:
            assert self.key_position is not None
            column = self.find[self.key_position]
            raise LayoutRefusal(
                LAYOUT_SERIES_NOT_FOUND,
                f"No row's {echo(column)!r} is {echo(series.select)!r}",
                {
                    "column": echo(column),
                    "column_position": self.key_position,
                    "select": echo(series.select),
                    "values": [echo(key) for key in sorted(self.keys_seen)],
                },
            )

    def _selected(self, index: int, cells: list[str]) -> bool:
        for position in self.identifier_positions:
            text = cells[position]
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
            return True
        text = cells[self.key_position]
        if is_missing(text, self.missing):
            raise self._refuse(
                LAYOUT_SERIES_KEY_MISSING,
                "is missing, so the row belongs to no series",
                index,
                self.key_position,
                text,
                "series_key",
            )
        key = text.strip()
        if self.profile.series is not None:
            if len(self.keys_seen) < REPORTED_SERIES_LIMIT:
                self.keys_seen.add(key)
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
                text,
                "series_key",
                first_row=self.first_key[0] + 1,
                first_value=echo(self.first_key[1]),
            )
        return True

    def _read_row(self, index: int, cells: list[str]) -> None:
        times: dict[int, When | None] = {}
        for position in self.times:
            text = cells[position]
            if is_missing(text, self.missing):
                times[position] = None
                continue
            try:
                when = read_time(
                    self._time_column(position).time,
                    text,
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
            if position not in self.tag_clocked:
                self._advance(position, index, position, text, when)
        for position in self.values:
            self._read_value(index, cells, position, times)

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
        self, index: int, cells: list[str], position: int, times: dict[int, When | None]
    ) -> None:
        text = cells[position]
        if is_missing(text, self.missing):
            return
        try:
            value = read_value(text, self.profile.number.decimal)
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
                cells[time_position],
                self._time_field(time_position),
                value_column=echo(self.find[position]),
            )
        name, unit = self._channel(index, cells, position, time_position, when)
        if isinstance(when, ParsedTimestamp):
            first = self.first_at_instant.setdefault((name, when.utc), index)
            if first != index:
                raise LayoutRefusal(
                    DUPLICATE_TIMESTAMP,
                    f"Column {echo(name)!r} reports two values at {when.utc.isoformat()}: "
                    f"rows {first + 1} and {index + 1}",
                    {
                        "column": echo(name),
                        "ts_utc": when.utc.isoformat(),
                        "row_indexes": [first, index],
                    },
                )
        if len(self.records) >= MAX_RECORDS:
            raise bound_refusal("records", MAX_RECORDS, len(self.records) + 1, row=index + 1)
        self.records.append(
            self._record(index, cells, position, time_position, when, name, unit, value)
        )

    def _channel(
        self, index: int, cells: list[str], position: int, time_position: int, when: When
    ) -> tuple[str, str | None]:
        if not self.long:
            return self.find[position], self.units[position]
        assert self.tag_position is not None
        tag = cells[self.tag_position]
        if is_missing(tag, self.missing):
            raise self._refuse(
                LAYOUT_TAG_MISSING,
                f"is missing for the reading in column {self.find[position]!r}",
                index,
                self.tag_position,
                tag,
                "tag",
                value_column=echo(self.find[position]),
            )
        name = tag.strip()
        unit = None
        if self.unit_position is not None:
            unit_text = cells[self.unit_position]
            unit = None if is_missing(unit_text, self.missing) else bare_unit(unit_text)
            known = self.channel_units.setdefault(name, unit)
            if known != unit:
                raise self._refuse(
                    LAYOUT_UNIT_CHANGED,
                    f"differs from the unit {known!r} tag {echo(name)!r} had",
                    index,
                    self.unit_position,
                    unit_text,
                    "unit",
                    tag=echo(name),
                    previous_unit=None if known is None else echo(known),
                )
        self._advance(
            (time_position, name), index, time_position, cells[time_position], when, tag=echo(name)
        )
        return name, unit

    def _record(
        self,
        index: int,
        cells: list[str],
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
            "time_raw": cells[time_position],
            "time_hours": 0.0,
            "ts_utc": None,
            "value_raw": cells[position],
            "value_numeric": value,
            "value_condition": FINITE_CONDITION,
            "unit_raw": unit[:UNIT_RAW_LIMIT] if unit else None,
            "raw_metadata": None,
            "channel_descriptor": {
                "header": self.find[position],
                "tag": name if self.long else None,
                "unit": unit,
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
                record["ts_utc"] = project_instant(record["time_hours"], origin_ts_utc)
                record["time_source"] = "projected"
                record["raw_metadata"] = {"time_source": "projected"}
        header_index = self.table.header_index
        return {
            "success": True,
            "raw_records": self.records,
            "metadata": {
                "total_rows": len(self.table.lines),
                "original_columns": list(self.find),
                "origin_provenance": "relative_frame" if relative else None,
                "origin_candidate_ts_utc": min(instants, default=None),
                "origin_ts_utc": origin,
                "identifiers": [
                    {
                        "column": self.find[position],
                        "column_position": position,
                        "value": self.identifiers[position][1]
                        if position in self.identifiers
                        else None,
                    }
                    for position in self.identifier_positions
                ],
                "accounting": {
                    "preamble_rows": header_index,
                    "header_row": header_index + 1,
                    "units_row": None if self.table.units is None else header_index + 2,
                    **self.counts,
                    "records_per_channel": per_channel,
                },
            },
        }


def execute(
    data: bytes,
    profile: LayoutProfile,
    *,
    timezone: str | None,
    origin_ts_utc: datetime | None = None,
    origin_kind: OriginKind | None = None,
) -> ParseResult:
    """Read a delimited export under a layout profile into raw records, or refuse it whole.

    Args:
        data: The file's bytes.
        profile: The validated layout profile.
        timezone: The upload's IANA zone, which places naive timestamps.
        origin_ts_utc: The run's origin, if one is known.
        origin_kind: Whether that origin was declared or derived.

    Returns:
        A successful result with a record for every finite value cell, or a failure whose
        ``error_code`` names the rule and whose ``error_context`` names the cell.
    """
    try:
        execution = _Execution(profile, read_table(data, profile), timezone)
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
