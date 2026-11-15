"""Executing a samples profile: one assay row per analyte cell, or the file refused."""

from __future__ import annotations

from app.core.assay_rows import ParsedAssayRow
from app.core.layout_profile.cells import CellRejected, When, is_missing, read_time, read_value
from app.core.layout_profile.container import Table, read_table
from app.core.layout_profile.executor import MAX_RECORDS, _Execution
from app.core.layout_profile.grammar import AnalyteColumn, LayoutProfile
from app.core.layout_profile.refusal import (
    LAYOUT_SAMPLE_CODE_MISSING,
    LAYOUT_UNIT_CONFLICT,
    LAYOUT_UNIT_MISSING,
    LayoutRefusal,
    bound_refusal,
    cell_refusal,
    echo,
)
from app.core.parse_refusal_codes import TIME_MISSING
from app.core.strict_timestamp import ParsedTimestamp

# The width of samples.sample_code; app.core does not import the models.
SAMPLE_CODE_CHARS = 100


class _SampleExecution(_Execution):
    """One pass over a samples table: each row's sample, its time and its analyte values."""

    def __init__(self, profile: LayoutProfile, table: Table, timezone: str | None) -> None:
        super().__init__(profile, table, timezone)
        self.code_position = profile.positions("sample_code")[0]
        self.time_position = self.times[0]
        self.analytes = {
            position: (column.metric, self._analyte_unit(position, column))
            for position, column in enumerate(profile.columns)
            if isinstance(column, AnalyteColumn)
        }
        self.rows: list[ParsedAssayRow] = []

    def _analyte_unit(self, position: int, column: AnalyteColumn) -> str:
        stated = self.units[position]
        units_row = self.table.units
        row_index = self.table.header_index + (0 if units_row is None else 1)
        if stated is not None and column.unit is not None and stated != column.unit:
            raise self._unit_refusal(
                LAYOUT_UNIT_CONFLICT,
                f"differs from {echo(column.unit)!r}, the unit the profile declares",
                row_index,
                position,
                stated,
                "unit",
                metric=column.metric,
                declared_unit=echo(column.unit),
            )
        unit = stated or column.unit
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
                metric=column.metric,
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
        **extra: object,
    ) -> LayoutRefusal:
        return cell_refusal(
            code,
            rule,
            row_index=row_index,
            column=self.find[position],
            column_position=position,
            field=field,
            text=text,
            **extra,
        )

    def _read_row(self, index: int, cells: list[str]) -> None:
        code = self._sample_code(index, cells)
        when = self._sample_time(index, cells)
        for position, (metric, unit) in self.analytes.items():
            text = cells[position]
            if is_missing(text, self.missing):
                continue
            try:
                value = read_value(text, self.profile.number.decimal)
            except CellRejected as exc:
                raise self._refuse(exc.code, exc.rule, index, position, text, "value") from exc
            if when is None:
                raise self._refuse(
                    TIME_MISSING,
                    f"is missing for the reading in column {echo(self.find[position])!r}",
                    index,
                    self.time_position,
                    cells[self.time_position],
                    self._time_field(self.time_position),
                    value_column=echo(self.find[position]),
                )
            if len(self.rows) >= MAX_RECORDS:
                raise bound_refusal("records", MAX_RECORDS, len(self.rows) + 1, row=index + 1)
            row = ParsedAssayRow(
                row_number=index + 1,
                sample_code=code,
                analyte=metric,
                value=value,
                unit=unit,
                source_field=self.find[position],
            )
            if isinstance(when, ParsedTimestamp):
                row.sample_ts_utc = when.utc
                row.sample_ts_raw = cells[self.time_position].strip()
                row.timestamp_timezone = when.timezone
                row.source_offset = when.source_offset
            else:
                row.sample_time_hours = when
            self.rows.append(row)

    def _sample_code(self, index: int, cells: list[str]) -> str:
        position = self.code_position
        text = cells[position]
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

    def _sample_time(self, index: int, cells: list[str]) -> When | None:
        position = self.time_position
        text = cells[position]
        if is_missing(text, self.missing):
            return None
        try:
            return read_time(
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


def read_samples(
    data: bytes, profile: LayoutProfile, *, timezone: str | None
) -> list[ParsedAssayRow]:
    """Read a samples table under its profile: one assay row per non-missing analyte cell.

    Args:
        data: The file's bytes.
        profile: A validated profile whose target is ``samples``.
        timezone: The upload's IANA zone, which places naive timestamps.

    Raises:
        LayoutRefusal: The code of the first rule the file breaks, with the cell it names.
    """
    execution = _SampleExecution(profile, read_table(data, profile), timezone)
    execution.run()
    return execution.rows
