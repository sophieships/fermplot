"""Parsing and validation for ``file_kind=assay`` CSV uploads."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from datetime import datetime

from pydantic import ValidationError

from app.core.assay_rows import (
    ASSAY_REPEAT_FIELDS,
    AssayCSVError,
    AssayParseResult,
    ParsedAssayRow,
    RepeatIdentity,
    read_repeat_label,
    read_repeat_ordinal,
)
from app.core.layout_profile import (
    NONDETECTS,
    CellRejected,
    Omissions,
    echo,
    read_result,
    unique_assay_rows,
)
from app.core.numeric_cells import MISSING_MARKERS, CellReading, read_cell
from app.core.profiled_samples import ProfiledSamplesReader
from app.core.quality import QUALITY_VALUES
from app.core.record_producer_registry import is_current, sample_reader_type
from app.core.source_file import read_source_bytes
from app.core.source_interpretation import SourceInterpretation, current_interpretation
from app.core.strict_timestamp import (
    SOURCE_INTERPRETATION_UNSUPPORTED,
    TimestampParseError,
    parse_timestamp,
)
from app.core.withdrawal_kinds import (
    UNKNOWN_WITHDRAWAL_KIND,
    WITHDRAWAL_KIND_REASON,
    WithdrawalKind,
    withdrawal_kind_from_label,
)
from app.kernel.refusals import CodedError
from app.schemas.sample_storage import STORAGE_LABEL_LIMIT, StorageLabel, StorageTemperature
from app.services.assay_failure_messages import (
    duplicate_assay_message,
    invalid_assay_repeat_message,
)
from app.services.assay_sample_metadata import validate_sample_metadata
from app.services.csv_reader import CsvStructureError, read_csv_document

REQUIRED_COLUMNS = ("sample_code", "analyte", "value", "unit")
TIME_COLUMNS = ("sample_time_hours", "sample_timestamp")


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
        raise AssayCSVError("Assay CSV requires a sample_time_hours or sample_timestamp column")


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
        raise AssayCSVError(f"Row {row_number}: provide sample_time_hours or sample_timestamp")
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


def _parse_volume(row: dict[str, str], columns: set[str], row_number: int) -> float | None:
    """Parse the optional sample_volume_ml cell, enforcing a positive value."""
    raw = row["sample_volume_ml"].strip() if "sample_volume_ml" in columns else ""
    if not raw:
        return None
    volume = _parse_float(raw, row_number=row_number, field="sample_volume_ml")
    if volume <= 0:
        raise AssayCSVError(
            f"Row {row_number}: sample_volume_ml must be greater than 0",
            context={"row": row_number, "field": "sample_volume_ml", "value": raw},
        )
    return volume


def _parse_kind(raw: str, row_number: int) -> WithdrawalKind | None:
    if not raw.strip():
        return None
    kind = withdrawal_kind_from_label(raw)
    if kind is None:
        raise AssayCSVError(
            f"Row {row_number}: withdrawal_kind {raw!r} {WITHDRAWAL_KIND_REASON}",
            code=UNKNOWN_WITHDRAWAL_KIND,
            context={
                "row": row_number,
                "field": "withdrawal_kind",
                "column": "withdrawal_kind",
                "value": raw,
                "rule": WITHDRAWAL_KIND_REASON,
            },
        )
    return kind


def _parse_storage(row: dict[str, str], row_number: int) -> dict[str, float | str] | None:
    raw = row.get("sample_storage", "").strip()
    origin = row.get("sample_storage_origin", "").strip()
    if not raw and not origin:
        return None
    try:
        storage = (
            StorageTemperature.model_validate(
                {
                    "temperature_c": _parse_float(
                        raw, row_number=row_number, field="sample_storage"
                    ),
                    "origin": origin,
                }
            )
            if origin
            else StorageLabel(label=raw)
        )
    except ValidationError as exc:
        raise AssayCSVError(
            f"Row {row_number}: sample_storage {raw!r} with origin {origin!r} must be "
            f"a label of at most {STORAGE_LABEL_LIMIT} characters without an origin, "
            "or a Celsius temperature with origin lab_preset or measured",
            context={"row": row_number, "field": "sample_storage", "value": raw, "origin": origin},
        ) from exc
    return storage.model_dump()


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


def _parse_repeat(row: dict[str, str], row_number: int) -> RepeatIdentity:
    field = "aliquot"
    try:
        aliquot = read_repeat_label(row.get(field, ""))
        field = "injection"
        injection = read_repeat_label(row.get(field, ""))
        field = "repeat"
        ordinal = read_repeat_ordinal(row.get(field, ""))
    except ValueError as exc:
        context: dict[str, object] = {
            "row": row_number,
            "field": field,
            "value": echo(row[field]),
            "rule": str(exc),
        }
        raise AssayCSVError(invalid_assay_repeat_message(context), context=context) from exc
    return aliquot, injection, ordinal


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
    censoring = None
    if value_raw.casefold() in NONDETECTS or value_raw.casefold() in MISSING_MARKERS:
        value = None
    elif value_raw.startswith(("<", ">", "≤", "≥")):
        try:
            value, censoring = read_result(value_raw, ".")
        except CellRejected as exc:
            raise AssayCSVError(f"Row {row_number}: value {exc.rule}") from exc
    else:
        value = _parse_float(value_raw, row_number=row_number, field="value")

    (
        sample_time_hours,
        sample_ts_utc,
        sample_ts_raw,
        timestamp_timezone,
        source_offset,
    ) = _parse_time_anchor(row, columns, row_number, interpretation)

    aliquot, injection, ordinal = _parse_repeat(row, row_number)
    return ParsedAssayRow(
        row_number=row_number,
        sample_code=sample_code,
        analyte=analyte,
        value=value,
        censoring=censoring,
        value_text=row["value"] if value is None else None,
        unit=unit,
        sample_name=_optional(row.get("sample_name", "")),
        sample_time_hours=sample_time_hours,
        sample_ts_utc=sample_ts_utc,
        sample_ts_raw=sample_ts_raw,
        timestamp_timezone=timestamp_timezone,
        source_offset=source_offset,
        phase_label=_optional(row.get("phase_label", "")),
        volume_ml=_parse_volume(row, columns, row_number),
        withdrawal_kind=_parse_kind(row.get("withdrawal_kind", ""), row_number),
        storage_condition=_parse_storage(row, row_number),
        method=_optional(row.get("method", "")),
        aliquot=aliquot,
        injection=injection,
        repeat_ordinal=ordinal,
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
        return AssayCSVError(message, code="assay_header_empty", context={"position": exc.position})
    if exc.code in {"quote_unterminated", "quote_misplaced"}:
        return AssayCSVError(message, context={"row": exc.row, "reason": exc.code})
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
    rows = [
        _parse_row(record, column_set, row_number=line_number, interpretation=interpretation)
        for line_number, record in records
        if record["value"].strip()
    ]
    if records and not rows:
        line, first = records[0]
        raise AssayCSVError(
            f"Row {line}: value is empty. The file has no assay results.",
            context={"row": line, "field": "value", "value": first["value"], "reason": "missing"},
        )
    return rows


def _validate_results(rows: Sequence[ParsedAssayRow], repeat_fields: Collection[str]) -> None:
    """Refuse an empty read, indistinguishable results, or conflicting sample fields."""
    if not rows:
        raise AssayCSVError("Assay CSV contains no data rows")
    seen_results: dict[tuple[str, str, RepeatIdentity], int] = {}
    for row in rows:
        identity = (row.sample_code, row.analyte, row.repeat_identity)
        if identity in seen_results:
            context: dict[str, object] = {
                "row": row.row_number,
                "previous_row": seen_results[identity],
                "sample_code": row.sample_code,
                "analyte": row.analyte,
                **{
                    field: value
                    for field, value in zip(ASSAY_REPEAT_FIELDS, row.repeat_identity, strict=True)
                    if field in repeat_fields
                },
            }
            raise AssayCSVError(
                duplicate_assay_message(context),
                code="assay_duplicate_result",
                context=context,
            )
        seen_results[identity] = row.row_number
    validate_sample_metadata(rows)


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
    repeat_fields: Collection[str]
    excel_time_rows = None
    omissions = []
    original: dict[int, dict[str, str]] = {}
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
        repeat_fields = columns
        original = dict(records)
    else:
        try:
            read = reader.read(payload, profile)
        except CodedError as exc:
            raise AssayCSVError(str(exc), code=exc.code, context=exc.context) from exc
        original_columns, rows = list(read.columns), read.rows
        repeat_fields = read.repeat_fields
        excel_time_rows = read.excel_time_rows
        omissions = read.omissions
    report = Omissions()
    rows = unique_assay_rows(rows, report, original)
    # The database distinguishes results for the same sample and analyte by repeat
    # ordinal. Number distinct labeled readings in source order only without a stated one.
    if original or reader is ProfiledSamplesReader:
        repeated: dict[tuple[str, str], list[ParsedAssayRow]] = {}
        for result in rows:
            if result.repeat_identity == (None, None, None):
                repeated.setdefault((result.sample_code, result.analyte), []).append(result)
        for results in repeated.values():
            if len(results) < 2:
                continue
            numeric = [r for r in results if r.value is not None and r.censoring is None]
            if original and len(
                {
                    tuple((k, v) for k, v in original[r.row_number].items() if k != "value")
                    for r in numeric
                }
            ) != len(numeric):
                continue
            for ordinal, result in enumerate(results, 1):
                result.repeat_ordinal = ordinal
    omissions.extend(report.groups.values())
    _validate_results(rows, repeat_fields)
    return AssayParseResult(
        rows=tuple(rows),
        original_columns=tuple(original_columns),
        checksum=checksum,
        excel_time_rows=excel_time_rows,
        omissions=omissions,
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
