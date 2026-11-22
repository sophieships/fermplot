"""Parsing and validation for ``file_kind=assay`` CSV uploads."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime

from app.core.assay_rows import ParsedAssayRow
from app.core.numeric_cells import CellReading, read_cell
from app.core.quality import QUALITY_VALUES
from app.core.record_producer_registry import is_current, sample_reader_type
from app.core.source_file import read_source_bytes
from app.core.source_interpretation import SourceInterpretation, current_interpretation
from app.core.strict_timestamp import (
    SOURCE_INTERPRETATION_UNSUPPORTED,
    TimestampParseError,
    parse_timestamp,
)
from app.kernel.refusals import CodedError
from app.services.csv_reader import CsvStructureError, read_csv_document
from app.services.run_frame_hours import ElapsedHoursDisagree, hours_on_origin

REQUIRED_COLUMNS = ("sample_code", "analyte", "value", "unit")
TIME_COLUMNS = ("sample_time_hours", "sample_timestamp")


@dataclass(frozen=True)
class AssayParseResult:
    """One immutable parse of retained bytes, including provenance and columns."""

    rows: tuple[ParsedAssayRow, ...]
    original_columns: tuple[str, ...]
    checksum: str

    def __iter__(self):
        """Iterate rows for compatibility with row-oriented consumers."""
        return iter(self.rows)

    def __len__(self) -> int:
        """Return the number of parsed assay result rows."""
        return len(self.rows)

    def __getitem__(self, index):
        """Return one row or row slice."""
        return self.rows[index]


@dataclass(frozen=True)
class ResolvedSampleMetadata:
    """Validated sample-scoped metadata coalesced across assay result rows."""

    sample_code: str
    sample_name: str | None
    sample_time_hours: float | None
    sample_ts_utc: datetime | None
    sample_ts_raw: str | None
    timestamp_timezone: str | None
    source_offset: str | None
    phase_label: str | None


class AssayCSVError(CodedError, ValueError):
    """Raised when an assay CSV is structurally invalid or a row fails validation."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "assay_csv_invalid",
        context: dict[str, object] | None = None,
    ) -> None:
        super().__init__(message, code=code, context=context)


def _optional(value: str) -> str | None:
    """Return a stripped string, or None when the cell is blank."""
    stripped = value.strip()
    return stripped or None


def _missing_required_columns(columns: Collection[str]) -> list[str]:
    """Return the required columns the header lacks, in their declared order."""
    return [name for name in REQUIRED_COLUMNS if name not in columns]


def _has_time_anchor(columns: Collection[str]) -> bool:
    """Return whether the header carries a sample time column."""
    return any(name in columns for name in TIME_COLUMNS)


def header_has_assay_columns(normalized_columns: Collection[str]) -> bool:
    """Return whether a normalized header has every column an assay parse requires."""
    return not _missing_required_columns(normalized_columns) and _has_time_anchor(
        normalized_columns
    )


def _require_columns(columns: set[str]) -> None:
    """Validate that required and time-anchor columns are present."""
    missing = _missing_required_columns(columns)
    if missing:
        raise AssayCSVError(f"Assay CSV missing required columns: {missing}")
    if not _has_time_anchor(columns):
        raise AssayCSVError(
            "Assay CSV requires a sample_time_hours or sample_timestamp column"
        )


_REFUSED_CELL = {
    CellReading.MISSING: "is missing",
    CellReading.NON_FINITE: "must be a finite number",
    CellReading.NOT_NUMERIC: "must be numeric",
}


def _parse_float(raw: str, *, row_number: int, field: str) -> float:
    """Parse a required finite numeric cell, raising a row-scoped error on failure."""
    reading, value = read_cell(raw)
    if value is None:
        raise AssayCSVError(
            f"Row {row_number}: {field} {_REFUSED_CELL[reading]}, got {raw!r}",
            context={"row": row_number, "field": field, "value": raw, "reason": reading.value},
        )
    return value


def _parse_time_anchor(
    row: dict[str, str],
    columns: set[str],
    row_number: int,
    interpretation: SourceInterpretation,
) -> tuple[float | None, datetime | None, str | None, str | None, str | None]:
    """Resolve the per-row time anchor from hours and/or timestamp columns."""
    sample_time_hours: float | None = None
    if "sample_time_hours" in columns:
        raw_hours = row["sample_time_hours"].strip()
        if raw_hours:
            sample_time_hours = _parse_float(
                raw_hours, row_number=row_number, field="sample_time_hours"
            )

    sample_ts_utc: datetime | None = None
    sample_ts_raw: str | None = None
    timestamp_timezone: str | None = None
    source_offset: str | None = None
    if "sample_timestamp" in columns:
        raw_ts = row["sample_timestamp"].strip()
        if raw_ts:
            try:
                parsed = parse_timestamp(
                    raw_ts,
                    interpretation,
                    row_number=row_number,
                    column_name="sample_timestamp",
                )
            except TimestampParseError as exc:
                raise AssayCSVError(
                    str(exc),
                    code=exc.code,
                    context=exc.context,
                ) from exc
            sample_ts_utc = parsed.utc
            sample_ts_raw = raw_ts
            timestamp_timezone = parsed.timezone
            source_offset = parsed.source_offset

    if sample_time_hours is None and sample_ts_utc is None:
        raise AssayCSVError(
            f"Row {row_number}: provide sample_time_hours or sample_timestamp"
        )
    return (
        sample_time_hours,
        sample_ts_utc,
        sample_ts_raw,
        timestamp_timezone,
        source_offset,
    )


def _parse_dilution(row: dict[str, str], columns: set[str], row_number: int) -> float | None:
    """Parse the optional dilution_factor cell, enforcing a positive value."""
    if "dilution_factor" not in columns:
        return None
    raw = row["dilution_factor"].strip()
    if not raw:
        return None
    dilution = _parse_float(raw, row_number=row_number, field="dilution_factor")
    if dilution <= 0:
        raise AssayCSVError(f"Row {row_number}: dilution_factor must be greater than 0")
    return dilution


def _parse_quality(row: dict[str, str], columns: set[str], row_number: int) -> str:
    """Parse the optional quality cell against the locked quality vocabulary."""
    if "quality" not in columns:
        return "good"
    raw = row["quality"].strip().lower()
    if not raw:
        return "good"
    if raw not in QUALITY_VALUES:
        raise AssayCSVError(
            f"Row {row_number}: quality must be one of {sorted(QUALITY_VALUES)}, got {raw!r}"
        )
    return raw


def _parse_row(
    row: dict[str, str],
    columns: set[str],
    row_number: int,
    interpretation: SourceInterpretation,
) -> ParsedAssayRow:
    """Validate one CSV row into a ParsedAssayRow, raising on any missing field."""
    sample_code = row["sample_code"].strip()
    if not sample_code:
        raise AssayCSVError(f"Row {row_number}: sample_code is required")
    analyte = row["analyte"].strip()
    if not analyte:
        raise AssayCSVError(f"Row {row_number}: analyte is required")
    unit = row["unit"].strip()
    if not unit:
        raise AssayCSVError(f"Row {row_number}: unit is required")
    value_raw = row["value"].strip()
    value = _parse_float(value_raw, row_number=row_number, field="value")

    (
        sample_time_hours,
        sample_ts_utc,
        sample_ts_raw,
        timestamp_timezone,
        source_offset,
    ) = _parse_time_anchor(row, columns, row_number, interpretation)

    return ParsedAssayRow(
        row_number=row_number,
        sample_code=sample_code,
        analyte=analyte,
        value=value,
        unit=unit,
        sample_name=_optional(row.get("sample_name", "")),
        sample_time_hours=sample_time_hours,
        sample_ts_utc=sample_ts_utc,
        sample_ts_raw=sample_ts_raw,
        timestamp_timezone=timestamp_timezone,
        source_offset=source_offset,
        phase_label=_optional(row.get("phase_label", "")),
        method=_optional(row.get("method", "")),
        preparation=_optional(row.get("preparation", "")),
        dilution_factor=_parse_dilution(row, columns, row_number),
        deviation_note=_optional(row.get("deviation_note", "")),
        quality=_parse_quality(row, columns, row_number),
    )


def _decoded(payload: bytes) -> str:
    try:
        return payload.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise AssayCSVError(
            "Assay CSV is not valid UTF-8",
            code="assay_csv_encoding_invalid",
            context={"byte_offset": exc.start},
        ) from exc


def _structure_error(exc: CsvStructureError) -> AssayCSVError:
    message = f"Assay CSV: {exc}"
    if exc.code == "header_duplicate":
        return AssayCSVError(
            message,
            code="assay_header_duplicate",
            context={
                "normalized_name": exc.name,
                "first_position": exc.first_position,
                "duplicate_position": exc.position,
            },
        )
    if exc.code == "header_empty":
        return AssayCSVError(
            message, code="assay_header_empty", context={"position": exc.position}
        )
    return AssayCSVError(message, context={"row": exc.row} if exc.row is not None else {})


def _read_assay_rows(
    text: str,
) -> tuple[list[str], list[str], list[tuple[int, dict[str, str]]]]:
    """Positionally parse decoded CSV after validating its entire header.

    Raises:
        AssayCSVError: The header or a record cannot be read, or a row is wider than
            the header, so its cells cannot be named.
    """
    try:
        document = read_csv_document(text)
    except CsvStructureError as exc:
        raise _structure_error(exc) from exc
    columns = list(document.normalized_columns)
    records: list[tuple[int, dict[str, str]]] = []
    for line_number, cells in document.records:
        if len(cells) > len(columns):
            raise AssayCSVError(f"Row {line_number}: has more columns than the header")
        padded_cells = [*cells, *([""] * (len(columns) - len(cells)))]
        records.append((line_number, dict(zip(columns, padded_cells, strict=True))))
    return list(document.original_columns), columns, records


def _rows_from_records(
    columns: list[str],
    records: list[tuple[int, dict[str, str]]],
    interpretation: SourceInterpretation,
) -> list[ParsedAssayRow]:
    """Validate read records into typed rows using their physical line numbers."""
    column_set = set(columns)
    _require_columns(column_set)
    return [
        _parse_row(record, column_set, row_number=line_number, interpretation=interpretation)
        for line_number, record in records
    ]


def _validate_results(rows: Sequence[ParsedAssayRow]) -> None:
    """Refuse a read with no result, a repeated sample/analyte or conflicting sample fields."""
    if not rows:
        raise AssayCSVError("Assay CSV contains no data rows")
    seen_results: dict[tuple[str, str], int] = {}
    for row in rows:
        identity = (row.sample_code, row.analyte)
        if identity in seen_results:
            previous_row = seen_results[identity]
            raise AssayCSVError(
                f"Rows {previous_row} and {row.row_number}: sample {row.sample_code!r} "
                f"repeats analyte {row.analyte!r}; only one result per sample/analyte "
                "per generation is supported, including different methods or preparations",
                code="assay_duplicate_result",
                context={"row": row.row_number, "previous_row": previous_row,
                         "sample_code": row.sample_code, "analyte": row.analyte},
            )
        seen_results[identity] = row.row_number
    _validate_sample_metadata(rows)


def _validate_sample_metadata(rows: Sequence[ParsedAssayRow]) -> None:
    """Reject conflicting sample-scoped values repeated for one sample code."""
    seen: dict[str, dict[str, tuple[object, object, int]]] = {}
    for row in rows:
        sample_values = (
            ("sample_name", row.sample_name, row.sample_name),
            ("sample_time_hours", row.sample_time_hours, row.sample_time_hours),
            ("sample_timestamp", row.sample_ts_utc, row.sample_ts_raw),
            ("phase_label", row.phase_label, row.phase_label),
        )
        values_by_field = seen.setdefault(row.sample_code, {})
        for field, semantic_value, display_value in sample_values:
            if semantic_value is None:
                continue
            previous = values_by_field.get(field)
            if previous is None:
                values_by_field[field] = (semantic_value, display_value, row.row_number)
                continue
            previous_value, previous_display, previous_row_number = previous
            if semantic_value != previous_value:
                raise AssayCSVError(
                    f"Sample {row.sample_code!r} has conflicting {field} values "
                    f"{previous_display!r} (row {previous_row_number}) and "
                    f"{display_value!r} (row {row.row_number})"
                )


def refuse_inconsistent_times(rows: Sequence[ParsedAssayRow], origin: datetime | None) -> None:
    """Refuse a row whose sample hours are not the hours of its timestamp on the run origin.

    Raises:
        AssayCSVError: ``time_inconsistent``, naming the row and both values.
    """
    if origin is None:
        return
    for row in rows:
        if row.sample_time_hours is None or row.sample_ts_utc is None:
            continue
        try:
            hours_on_origin("sample_time_hours", row.sample_ts_utc, origin, row.sample_time_hours)
        except ElapsedHoursDisagree as exc:
            timestamp = row.sample_ts_raw or row.sample_ts_utc.isoformat()
            raise AssayCSVError(
                f"Row {row.row_number}: sample_timestamp {timestamp!r} is "
                f"{exc.derived_hours:.6f} h after the run origin but sample_time_hours "
                f"says {exc.supplied_hours:.6f} h",
                code="time_inconsistent",
                context={
                    "row": row.row_number,
                    "column": "sample_time_hours",
                    "value": exc.supplied_hours,
                    "sample_code": row.sample_code,
                    "sample_timestamp": timestamp,
                    "timestamp_hours": round(exc.derived_hours, 6),
                },
            ) from exc


def resolve_sample_metadata(
    rows: Sequence[ParsedAssayRow],
) -> dict[str, ResolvedSampleMetadata]:
    """Coalesce validated sample metadata without changing source rows."""
    _validate_sample_metadata(rows)
    resolved: dict[str, ResolvedSampleMetadata] = {}
    for row in rows:
        current = resolved.get(row.sample_code)
        if current is None:
            resolved[row.sample_code] = ResolvedSampleMetadata(
                sample_code=row.sample_code,
                sample_name=row.sample_name,
                sample_time_hours=row.sample_time_hours,
                sample_ts_utc=row.sample_ts_utc,
                sample_ts_raw=row.sample_ts_raw,
                timestamp_timezone=row.timestamp_timezone,
                source_offset=row.source_offset,
                phase_label=row.phase_label,
            )
            continue

        sample_ts_utc = current.sample_ts_utc
        sample_ts_raw = current.sample_ts_raw
        if sample_ts_utc is None and row.sample_ts_utc is not None:
            sample_ts_utc = row.sample_ts_utc
            sample_ts_raw = row.sample_ts_raw

        timestamp_timezone = current.timestamp_timezone
        if timestamp_timezone is None and row.timestamp_timezone is not None:
            timestamp_timezone = row.timestamp_timezone
        source_offset = current.source_offset
        if source_offset is None and row.source_offset is not None:
            source_offset = row.source_offset

        resolved[row.sample_code] = ResolvedSampleMetadata(
            sample_code=row.sample_code,
            sample_name=(
                current.sample_name if current.sample_name is not None else row.sample_name
            ),
            sample_time_hours=(
                current.sample_time_hours
                if current.sample_time_hours is not None
                else row.sample_time_hours
            ),
            sample_ts_utc=sample_ts_utc,
            sample_ts_raw=sample_ts_raw,
            timestamp_timezone=timestamp_timezone,
            source_offset=source_offset,
            phase_label=(
                current.phase_label if current.phase_label is not None else row.phase_label
            ),
        )
    return resolved


def parse_assay_csv(
    file_path: str,
    interpretation: SourceInterpretation | None = None,
    *,
    expected_checksum: str | None = None,
) -> AssayParseResult:
    """Read, verify, parse, and validate an assay source with its interpretation's reader.

    A plain assay CSV is parsed here; an interpretation with a registered assay reader,
    such as a layout profile's, is read by that reader.

    Raises:
        SourceFileError: If the file cannot be read or is not the uploaded file.
        AssayCSVError: On missing required columns, an empty data section, a ragged
            row, any per-row validation failure, or a reader's refusal under the
            reader's code and context.
    """
    payload, checksum = read_source_bytes(file_path, expected_checksum)
    profile = interpretation or current_interpretation("assay", None)
    reader = sample_reader_type(profile)
    if reader is None:
        if not is_current(profile):
            raise AssayCSVError(
                "Stored source interpretation requires unavailable parser profile "
                f"{profile.parser_version!r}/{profile.timestamp_policy!r}",
                code=SOURCE_INTERPRETATION_UNSUPPORTED,
                context={
                    "parser_version": profile.parser_version,
                    "timestamp_policy": profile.timestamp_policy,
                },
            )
        original_columns, columns, records = _read_assay_rows(_decoded(payload))
        rows = _rows_from_records(columns, records, profile)
    else:
        try:
            read = reader.read(payload, profile)
        except CodedError as exc:
            raise AssayCSVError(str(exc), code=exc.code, context=exc.context) from exc
        original_columns, rows = list(read.columns), read.rows
    _validate_results(rows)
    return AssayParseResult(
        rows=tuple(rows),
        original_columns=tuple(original_columns),
        checksum=checksum,
    )


def summarize_assay_csv(result: AssayParseResult) -> dict[str, object]:
    """Derive a lightweight summary without reopening or reparsing the source."""
    sample_codes = {row.sample_code for row in result.rows}
    return {
        "total_rows": len(result.rows),
        "original_columns": list(result.original_columns),
        "sample_count": len(sample_codes),
        "result_count": len(result.rows),
    }
