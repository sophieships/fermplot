"""Executing a samples profile: one assay row per analyte cell, or the file refused."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime
from math import isfinite
from typing import Any, TypeVar

from pydantic import ValidationError

from app.core.assay_rows import (
    ASSAY_REPEAT_FIELDS,
    AssayRead,
    ParsedAssayRow,
    read_repeat_label,
    read_repeat_ordinal,
)
from app.core.layout_profile.cells import CellRejected, When, clock_zone, is_missing
from app.core.layout_profile.clock_review import RecordingClock
from app.core.layout_profile.columns import (
    AnalyteColumn,
    SampleStorageColumn,
    SampleVolumeColumn,
    WithdrawalKindColumn,
)
from app.core.layout_profile.container import Table
from app.core.layout_profile.executor import MAX_RECORDS, _Execution, read_file
from app.core.layout_profile.grammar import LayoutProfile
from app.core.layout_profile.numbers import NONDETECTS, measurement_token
from app.core.layout_profile.record_batch import RecordBatch
from app.core.layout_profile.records import raw_record
from app.core.layout_profile.refusal import (
    LAYOUT_DISPLAY_SCALED,
    LAYOUT_SAMPLE_CODE_MISSING,
    LAYOUT_UNIT_CONFLICT,
    LAYOUT_UNIT_MISSING,
    LayoutRefusal,
    bound_refusal,
    cell_refusal,
    echo,
)
from app.core.layout_profile.workbook import SheetTable
from app.core.layout_profile.workbook_cells import (
    Cell,
    Typed,
    cell_result,
    cell_text,
    cell_time,
    cell_value,
)
from app.core.parse_refusal_codes import TIME_MISSING
from app.core.record_producers import ParseResult
from app.core.strict_timestamp import ParsedTimestamp
from app.core.withdrawal_kinds import (
    UNKNOWN_WITHDRAWAL_KIND,
    WITHDRAWAL_KIND_REASON,
    WithdrawalKind,
    withdrawal_kind_from_label,
)
from app.schemas.sample_storage import STORAGE_LABEL_LIMIT, StorageLabel, StorageTemperature

# The width of samples.sample_code; app.core does not import the models.
SAMPLE_CODE_CHARS = 100
_ML_PER_UNIT = {"L": 1000.0, "mL": 1.0, "uL": 0.001, "µL": 0.001, "μL": 0.001}
_RepeatValue = TypeVar("_RepeatValue", str, int)


class _SampleExecution(_Execution):
    """One pass over a samples table: each row's sample, its time and its analyte values."""

    def __init__(
        self,
        profile: LayoutProfile,
        table: Table | SheetTable,
        timezone: str | None,
        *,
        preview_limit: int | None = None,
    ) -> None:
        super().__init__(profile, table, timezone)
        self.preview_limit = preview_limit
        self.non_detects = 0
        self.code_position = profile.positions("sample_code")[0]
        self.time_position = self.times[0]
        self.analytes = {
            position: (
                column.metric,
                self._column_unit(position, column.unit, metric=column.metric),
            )
            for position, column in enumerate(profile.columns)
            if isinstance(column, AnalyteColumn)
        }
        self.volume_position = next(iter(profile.positions("sample_volume")), None)
        self.kind_position = next(iter(profile.positions("withdrawal_kind")), None)
        self.storage_position = next(iter(profile.positions("sample_storage")), None)
        self.repeat_positions = {
            role: next(iter(profile.positions(role)), None)
            for role in ("aliquot", "injection", "repeat")
        }
        self.volume_factor = 1.0
        if self.volume_position is not None:
            column = profile.columns[self.volume_position]
            assert isinstance(column, SampleVolumeColumn)
            self._column_unit(self.volume_position, column.unit)
            self.volume_factor = _ML_PER_UNIT[column.unit]
        self.rows: list[ParsedAssayRow] = []

    def _column_unit(self, position: int, declared: str | None, **extra: Any) -> str:
        stated = self.units[position]
        units_row = self.table.units
        header_end = self.table.header_index + self.table.header_rows - 1
        row_index = header_end + (0 if units_row is None else 1)
        if stated is not None and declared is not None and stated != declared:
            raise self._unit_refusal(
                LAYOUT_UNIT_CONFLICT,
                f"differs from {echo(declared)!r}, the unit the profile declares",
                row_index,
                position,
                stated,
                "unit",
                **extra,
                declared_unit=echo(declared),
            )
        unit = stated or declared
        if unit is None:
            text, field = (
                (self.find[position], "header")
                if units_row is None
                else (units_row[position], "unit")
            )
            raise self._unit_refusal(
                LAYOUT_UNIT_MISSING,
                "names no unit, and the profile declares none",
                row_index,
                position,
                text,
                field,
                **extra,
            )
        return unit

    def _unit_refusal(
        self,
        code: str,
        rule: str,
        row_index: int,
        position: int,
        text: str,
        field: str,
        **extra: Any,
    ) -> LayoutRefusal:
        return cell_refusal(
            code,
            rule,
            row_index=row_index,
            column=self.find[position],
            column_position=position,
            field=field,
            text=text,
            **self.table.where(row_index, position),
            **extra,
        )

    def read_count(self) -> int:
        return len(self.rows) + self.buffer.count + self.non_detects

    def _read_row(self, index: int, cells: Sequence[Cell]) -> None:
        code = self._sample_code(index, cells)
        when = self._sample_time(index, cells)
        if self.recording is not None and isinstance(when, ParsedTimestamp):
            self.recording.place(when, index + 1, self.time_position)
        volume = self._sample_volume(index, cells)
        kind = self._withdrawal_kind(index, cells)
        storage = self._storage_condition(index, cells)
        aliquot = self._repeat_cell(index, cells, "aliquot", read_repeat_label)
        injection = self._repeat_cell(index, cells, "injection", read_repeat_label)
        ordinal = self._repeat_cell(index, cells, "repeat", read_repeat_ordinal)
        for position, (metric, unit) in self.analytes.items():
            cell = cells[position]
            text = cell_text(cell)
            if isinstance(cell, str) and is_missing(cell, self.missing):
                continue
            if isinstance(cell, str) and cell.strip().casefold() in NONDETECTS:
                self.non_detects += 1
                error = self._refuse("not_detected", "Not detected", index, position, text, "value")
                self.omissions.add(
                    error,
                    metric,
                    text,
                    position,
                    self.table.where(index, position),
                    cell_text(cells[self.time_position]),
                )
                continue
            percent = (
                cell.rstrip().endswith("%")
                if isinstance(cell, str)
                else cell.percent_format is not None
            )
            if (position, "") in self.percents and not percent:
                error = self._refuse(
                    LAYOUT_DISPLAY_SCALED,
                    "Plain number in a column with Excel percentages",
                    index,
                    position,
                    text,
                    "value",
                )
                self.omissions.add(
                    error,
                    metric,
                    text,
                    position,
                    self.table.where(index, position),
                    cell_text(cells[self.time_position]),
                )
                continue
            if percent and unit != "%":
                raise self._refuse(
                    LAYOUT_DISPLAY_SCALED,
                    "shows percent in a different unit",
                    index,
                    position,
                    text,
                    "value",
                    format=cell.percent_format if isinstance(cell, Typed) else "%",
                )
            try:
                if percent and isinstance(cell, str):
                    cell = measurement_token(cell)
                value, censoring = cell_result(
                    cell, self.profile.number.decimal, grouping=self.profile.number.grouping
                )
            except CellRejected as exc:
                raise self._refuse(exc.code, exc.rule, index, position, text, "value") from exc
            if when is None:
                raise self._refuse(
                    TIME_MISSING,
                    f"is missing for the reading in column {echo(self.find[position])!r}",
                    index,
                    self.time_position,
                    cell_text(cells[self.time_position]),
                    self._time_field(self.time_position),
                    value_column=echo(self.find[position]),
                )
            if isinstance(when, ParsedTimestamp) and isinstance(self.table, SheetTable):
                self.table.timestamp_context(index, self.time_position)
            count = len(self.rows) + self.buffer.count
            limit = self.preview_limit if self.preview_limit is not None else MAX_RECORDS
            if count >= limit:
                raise bound_refusal("records", limit, count + 1, row=index + 1)
            if self.preview_limit is not None:
                self.buffer.append(
                    raw_record(
                        self.profile,
                        self.table,
                        index,
                        cells,
                        position,
                        self.time_position,
                        when,
                        metric,
                        unit,
                        value,
                    )
                )
                continue
            row = ParsedAssayRow(
                row_number=index + 1,
                sample_code=code,
                analyte=metric,
                value=value,
                unit=unit,
                censoring=censoring,
                source_field=self.find[position],
                volume_ml=volume,
                withdrawal_kind=kind,
                storage_condition=storage,
                aliquot=aliquot,
                injection=injection,
                repeat_ordinal=ordinal,
            )
            if isinstance(when, ParsedTimestamp):
                row.sample_ts_utc = when.utc
                row.sample_ts_raw = cell_text(cells[self.time_position]).strip()
                row.timestamp_timezone = when.timezone
                row.source_offset = when.source_offset
            else:
                row.sample_time_hours = when
            self.rows.append(row)

    def _repeat_cell(
        self,
        index: int,
        cells: Sequence[Cell],
        role: str,
        reader: Callable[[str], _RepeatValue | None],
    ) -> _RepeatValue | None:
        position = self.repeat_positions[role]
        if position is None:
            return None
        text = cell_text(cells[position])
        if is_missing(text, self.missing):
            return None
        try:
            return reader(text)
        except ValueError as exc:
            raise self._refuse("assay_csv_invalid", str(exc), index, position, text, role) from exc

    def _sample_volume(self, index: int, cells: Sequence[Cell]) -> float | None:
        position = self.volume_position
        if position is None:
            return None
        cell = cells[position]
        text = cell_text(cell)
        if isinstance(cell, str) and is_missing(cell, self.missing):
            return None
        try:
            volume = (
                cell_value(cell, self.profile.number.decimal, grouping=self.profile.number.grouping)
                * self.volume_factor
            )
        except CellRejected as exc:
            raise self._refuse(exc.code, exc.rule, index, position, text, "sample_volume") from exc
        if not isfinite(volume) or volume <= 0:
            raise self._refuse(
                "sample_volume_invalid",
                "must be positive and finite in mL",
                index,
                position,
                text,
                "sample_volume",
            )
        return volume

    def _withdrawal_kind(self, index: int, cells: Sequence[Cell]) -> WithdrawalKind | None:
        position = self.kind_position
        if position is None:
            return None
        text = cell_text(cells[position])
        if is_missing(text, self.missing):
            return None
        column = self.profile.columns[position]
        assert isinstance(column, WithdrawalKindColumn)
        kind = withdrawal_kind_from_label(text, column.labels)
        if kind is None:
            raise self._refuse(
                UNKNOWN_WITHDRAWAL_KIND,
                WITHDRAWAL_KIND_REASON,
                index,
                position,
                text,
                "withdrawal_kind",
            )
        return kind

    def _storage_condition(
        self, index: int, cells: Sequence[Cell]
    ) -> dict[str, float | str] | None:
        position = self.storage_position
        if position is None:
            return None
        cell = cells[position]
        text = cell_text(cell)
        column = self.profile.columns[position]
        assert isinstance(column, SampleStorageColumn)
        if isinstance(cell, str) and is_missing(text, self.missing):
            return None
        try:
            storage = (
                StorageLabel(label=text)
                if column.origin is None
                else StorageTemperature(
                    temperature_c=cell_value(
                        cell, self.profile.number.decimal, grouping=self.profile.number.grouping
                    ),
                    origin=column.origin,
                )
            )
        except CellRejected as exc:
            raise self._refuse(exc.code, exc.rule, index, position, text, "sample_storage") from exc
        except ValidationError as exc:
            rule = (
                f"must be a nonblank label of at most {STORAGE_LABEL_LIMIT} characters"
                if column.origin is None
                else "must be a finite temperature in degrees Celsius"
            )
            raise self._refuse(
                "sample_storage_invalid", rule, index, position, text, "sample_storage"
            ) from exc
        return storage.model_dump()

    def _sample_code(self, index: int, cells: Sequence[Cell]) -> str:
        position = self.code_position
        text = cell_text(cells[position])
        if is_missing(text, self.missing):
            raise self._refuse(
                LAYOUT_SAMPLE_CODE_MISSING,
                "is missing, so the row names no sample",
                index,
                position,
                text,
                "sample_code",
            )
        code = text.strip()
        if len(code) > SAMPLE_CODE_CHARS:
            raise bound_refusal(
                "sample_code_chars",
                SAMPLE_CODE_CHARS,
                len(code),
                row=index + 1,
                column=echo(self.find[position]),
                column_position=position,
                value=echo(code),
            )
        return code

    def _sample_time(self, index: int, cells: Sequence[Cell]) -> When | None:
        position = self.time_position
        cell = cells[position]
        text = cell_text(cell)
        if isinstance(cell, str) and is_missing(cell, self.missing):
            return None
        try:
            return cell_time(
                self._time_column(position).time,
                cell,
                decimal=self.profile.number.decimal,
                grouping=self.profile.number.grouping,
                zone=clock_zone(self._time_column(position).time, self.find, self.timezone),
                row_number=index + 1,
                column_name=self.find[position],
            )
        except CellRejected as exc:
            raise self._refuse(
                exc.code, exc.rule, index, position, text, self._time_field(position)
            ) from exc


def read_samples(data: bytes, profile: LayoutProfile, *, timezone: str | None) -> AssayRead:
    """Read a samples table under its profile: one assay row per non-missing analyte cell.

    Args:
        data: The file's bytes.
        profile: A validated profile whose target is ``samples``.
        timezone: The upload's IANA zone, which places naive timestamps.

    Raises:
        LayoutRefusal: The code of the first rule the file breaks, with the cell it names.
    """
    execution = _SampleExecution(profile, read_file(data, profile), timezone)
    execution.run()
    table = execution.table
    return AssayRead(
        columns=profile.header.find,
        rows=execution.rows,
        omissions=list(execution.omissions.groups.values()),
        repeat_fields=tuple(role for role in ASSAY_REPEAT_FIELDS if profile.positions(role)),
        excel_time_rows=table.excel_time_rows if isinstance(table, SheetTable) else None,
    )


def preview_samples(
    data: bytes,
    profile: LayoutProfile,
    timezone: str | None,
    *,
    limit: int,
    batch: RecordBatch | None = None,
    uploaded_at: datetime | None = None,
) -> ParseResult:
    """Read assay channels for a bounded preview, validating the sample fields as well."""
    execution = _SampleExecution(profile, read_file(data, profile), timezone, preview_limit=limit)
    execution.recording = RecordingClock(data, None, uploaded_at)
    execution.run(batch)
    return execution.result(None, None)
