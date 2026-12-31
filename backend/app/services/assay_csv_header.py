"""Shared header checks for file-kind inference and the assay reader."""

from collections.abc import Collection

from app.core.assay_rows import AssayCSVError
from app.core.layout_profile import possible_sample_clock
from app.services.csv_reader import CsvStructureError, read_csv_document

REQUIRED_COLUMNS = ("sample_code", "analyte", "value", "unit")
TIME_COLUMNS = ("sample_time_hours", "sample_timestamp")


def _missing_required_columns(columns: Collection[str]) -> list[str]:
    """Return the required columns the header lacks, in their declared order."""
    return [name for name in REQUIRED_COLUMNS if name not in columns]


def _has_time_anchor(columns: Collection[str]) -> bool:
    """Return whether the header carries a sample time column."""
    return any(name in columns for name in TIME_COLUMNS)


_SAMPLE_KEYS = {
    "sample",
    "sample_code",
    "sample id",
    "sample_id",
    "well",
    "well id",
    "well_id",
    "well position",
    "well_position",
}


def endpoint_key(columns: Collection[str]) -> str | None:
    """Identify the sole sample key of a table without a collection time."""
    keys = _SAMPLE_KEYS.intersection(columns)
    if not keys:
        keys = {"sample_name", "sample name"}.intersection(columns)
    if len(keys) != 1 or len(columns) < 2 or _has_time_anchor(columns):
        return None
    if any(possible_sample_clock(name) for name in columns):
        return None
    return keys.pop()


def header_has_assay_columns(normalized_columns: Collection[str]) -> bool:
    """Return whether a normalized header has every column an assay parse requires."""
    return endpoint_key(normalized_columns) is not None or (
        not _missing_required_columns(normalized_columns) and _has_time_anchor(normalized_columns)
    )


def require_timed_columns(columns: set[str]) -> None:
    """Validate that required and time-anchor columns are present."""
    missing = _missing_required_columns(columns)
    if missing:
        raise AssayCSVError(f"Assay CSV missing required columns: {missing}")
    if not _has_time_anchor(columns):
        raise AssayCSVError("Assay CSV requires a sample_time_hours or sample_timestamp column")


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


def read_assay_rows(
    payload: bytes,
) -> tuple[list[str], list[str], list[tuple[int, dict[str, str]]]]:
    """Positionally parse decoded CSV after validating its entire header.

    Raises:
        AssayCSVError: The header or a record cannot be read, or a row is wider than
            the header, so its cells cannot be named.
    """
    try:
        document = read_csv_document(_decoded(payload))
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
