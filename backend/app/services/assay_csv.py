"""Parsing and validation for ``file_kind=assay`` CSV uploads."""

from __future__ import annotations

import csv
import hashlib
import io
import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from app.core.source_interpretation import SourceInterpretation, current_interpretation
from app.core.strict_timestamp import TimestampParseError, parse_timestamp

REQUIRED_COLUMNS = ("sample_code", "analyte", "value", "unit")
TIME_COLUMNS = ("sample_time_hours", "sample_timestamp")
QUALITY_VALUES = frozenset({"good", "suspect", "bad"})

@dataclass
class ParsedAssayRow:
    """One validated assay CSV row: sample-level fields plus a single result."""

    row_number: int
    sample_code: str
    analyte: str
    value: float
    unit: str
    sample_name: str | None = None
    sample_time_hours: float | None = None
    sample_ts_utc: datetime | None = None
    sample_ts_raw: str | None = None
    timestamp_timezone: str | None = None
    source_offset: str | None = None
    phase_label: str | None = None
    method: str | None = None
    preparation: str | None = None
    dilution_factor: float | None = None
    deviation_note: str | None = None
    quality: str = "good"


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
class _AssayHeaderField:
    """Map one source header position to its parser field name."""

    original_name: str
    normalized_name: str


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


class AssayCSVError(ValueError):
    """Raised when an assay CSV is structurally invalid or a row fails validation."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "assay_csv_invalid",
        context: dict[str, object] | None = None,
    ) -> None:
        self.code = code
        self.context = dict(context or {})
        super().__init__(message)


def _optional(value: str) -> str | None:
    """Return a stripped string, or None when the cell is blank."""
    stripped = value.strip()
    return stripped or None


def _require_columns(columns: set[str]) -> None:
    """Validate that required and time-anchor columns are present."""
    missing = [name for name in REQUIRED_COLUMNS if name not in columns]
    if missing:
        raise AssayCSVError(f"Assay CSV missing required columns: {missing}")
    if not any(name in columns for name in TIME_COLUMNS):
        raise AssayCSVError(
            "Assay CSV requires a sample_time_hours or sample_timestamp column"
        )


def _parse_float(raw: str, *, row_number: int, field: str) -> float:
    """Parse a required finite numeric cell, raising a row-scoped error on failure."""
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise AssayCSVError(f"Row {row_number}: {field} must be numeric, got {raw!r}") from exc
    if not math.isfinite(value):
        raise AssayCSVError(f"Row {row_number}: {field} must be a finite number, got {raw!r}")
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
    if not value_raw:
        raise AssayCSVError(f"Row {row_number}: value is required")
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


def _read_source_bytes(file_path: str, expected_checksum: str | None) -> tuple[str, str]:
    """Read retained bytes once and verify their identity before CSV parsing."""
    try:
        with open(file_path, "rb") as handle:
            payload = handle.read()
    except OSError as exc:
        raise AssayCSVError(
            f"Could not read assay CSV: {exc}",
            code="assay_source_read_failed",
        ) from exc

    actual_checksum = hashlib.sha256(payload).hexdigest()
    if expected_checksum is not None and actual_checksum != expected_checksum.lower():
        raise AssayCSVError(
            "Retained assay source checksum changed before parsing",
            code="assay_source_checksum_mismatch",
            context={
                "expected_checksum": expected_checksum,
                "actual_checksum": actual_checksum,
            },
        )
    try:
        return payload.decode("utf-8-sig"), actual_checksum
    except UnicodeDecodeError as exc:
        raise AssayCSVError(
            "Assay CSV is not valid UTF-8",
            code="assay_csv_encoding_invalid",
            context={"byte_offset": exc.start},
        ) from exc


def _normalize_headers(raw_columns: list[str]) -> tuple[_AssayHeaderField, ...]:
    """Case-fold and trim headers, rejecting ambiguity before row dictionaries exist."""
    fields: list[_AssayHeaderField] = []
    positions: dict[str, int] = {}
    for position, raw_name in enumerate(raw_columns, start=1):
        original = raw_name.strip().lstrip("\ufeff").strip()
        normalized = original.casefold()
        if not normalized:
            raise AssayCSVError(
                f"Assay CSV header column {position} is empty after normalization",
                code="assay_header_empty",
                context={"position": position},
            )
        first_position = positions.get(normalized)
        if first_position is not None:
            raise AssayCSVError(
                f"Assay CSV header {normalized!r} is duplicated at columns "
                f"{first_position} and {position}",
                code="assay_header_duplicate",
                context={
                    "normalized_name": normalized,
                    "first_position": first_position,
                    "duplicate_position": position,
                },
            )
        positions[normalized] = position
        fields.append(
            _AssayHeaderField(
                original_name=original,
                normalized_name=normalized,
            )
        )
    return tuple(fields)


def _read_assay_rows(
    text: str,
) -> tuple[list[str], list[str], list[tuple[int, dict[str, str]]]]:
    """Positionally parse decoded CSV after validating its entire header."""
    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        raw_columns = next(reader)
    except StopIteration as exc:
        raise AssayCSVError("Assay CSV has no header row") from exc
    except csv.Error as exc:
        raise AssayCSVError(f"Assay CSV header is invalid: {exc}") from exc

    header_fields = _normalize_headers(raw_columns)
    original_columns = [field.original_name for field in header_fields]
    columns = [field.normalized_name for field in header_fields]
    records: list[tuple[int, dict[str, str]]] = []
    try:
        for cells in reader:
            if len(cells) > len(columns):
                raise AssayCSVError(
                    f"Row {reader.line_num}: has more columns than the header"
                )
            padded_cells = [*cells, *([""] * (len(columns) - len(cells)))]
            record = dict(zip(columns, padded_cells, strict=True))
            if not any(value.strip() for value in record.values()):
                continue  # Skip blank lines, matching lenient CSV handling elsewhere.
            records.append((reader.line_num, record))
    except csv.Error as exc:
        raise AssayCSVError(
            f"Assay CSV row {reader.line_num} is invalid: {exc}",
            context={"row": reader.line_num},
        ) from exc
    return original_columns, columns, records


def _rows_from_records(
    columns: list[str],
    records: list[tuple[int, dict[str, str]]],
    interpretation: SourceInterpretation,
) -> list[ParsedAssayRow]:
    """Validate read records into typed rows using their physical line numbers."""
    column_set = set(columns)
    _require_columns(column_set)
    if not records:
        raise AssayCSVError("Assay CSV contains no data rows")
    rows = [
        _parse_row(record, column_set, row_number=line_number, interpretation=interpretation)
        for line_number, record in records
    ]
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
    return rows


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
    """Read, verify, parse, and validate an assay CSV.

    Raises:
        AssayCSVError: On unreadable files, missing required columns, an empty
            data section, a ragged row, or any per-row validation failure.
    """
    text, checksum = _read_source_bytes(file_path, expected_checksum)
    original_columns, columns, records = _read_assay_rows(text)
    profile = interpretation or current_interpretation("assay", None)
    rows = _rows_from_records(columns, records, profile)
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
