"""Parsing and validation for offline assay CSV uploads.

An assay CSV carries one row per sample x analyte with method-metadata columns,
which is a distinct shape from the continuous time-series exports handled by
``CSVProcessor``. The ``file_kind=assay`` upload selector is the explicit signal
that routes a file here; this module never infers assay shape from arbitrary CSVs.

Schema (header row required; column order does not matter):

Required columns:
    - ``sample_code``: stable sample identifier within the run
    - ``analyte``: canonical ``MeasurementType`` code (must already exist)
    - ``value``: numeric assay value
    - ``unit``: ``Unit`` symbol (must already exist)
    - a time anchor: ``sample_time_hours`` and/or ``sample_timestamp`` (at least
      one non-empty per row)

Optional columns:
    - ``sample_name``, ``phase_label``
    - ``method``, ``preparation``, ``dilution_factor`` (>0), ``deviation_note``
    - ``quality`` (one of ``good``, ``suspect``, ``bad``; defaults to ``good``)
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import pandas as pd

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
    phase_label: str | None = None
    method: str | None = None
    preparation: str | None = None
    dilution_factor: float | None = None
    deviation_note: str | None = None
    quality: str = "good"


class AssayCSVError(ValueError):
    """Raised when an assay CSV is structurally invalid or a row fails validation."""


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
    """Parse a required numeric cell, raising a row-scoped error on failure."""
    try:
        return float(raw)
    except (TypeError, ValueError) as exc:
        raise AssayCSVError(f"Row {row_number}: {field} must be numeric, got {raw!r}") from exc


def _parse_time_anchor(
    row: dict[str, str],
    columns: set[str],
    row_number: int,
) -> tuple[float | None, datetime | None, str | None]:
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
    if "sample_timestamp" in columns:
        raw_ts = row["sample_timestamp"].strip()
        if raw_ts:
            parsed = pd.to_datetime(raw_ts, utc=True, errors="coerce")
            if pd.isna(parsed):
                raise AssayCSVError(
                    f"Row {row_number}: sample_timestamp is not a valid timestamp: {raw_ts!r}"
                )
            sample_ts_utc = parsed.to_pydatetime()
            sample_ts_raw = raw_ts

    if sample_time_hours is None and sample_ts_utc is None:
        raise AssayCSVError(
            f"Row {row_number}: provide sample_time_hours or sample_timestamp"
        )
    return sample_time_hours, sample_ts_utc, sample_ts_raw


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


def _parse_row(row: dict[str, str], columns: set[str], row_number: int) -> ParsedAssayRow:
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

    sample_time_hours, sample_ts_utc, sample_ts_raw = _parse_time_anchor(
        row, columns, row_number
    )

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
        phase_label=_optional(row.get("phase_label", "")),
        method=_optional(row.get("method", "")),
        preparation=_optional(row.get("preparation", "")),
        dilution_factor=_parse_dilution(row, columns, row_number),
        deviation_note=_optional(row.get("deviation_note", "")),
        quality=_parse_quality(row, columns, row_number),
    )


def parse_assay_csv(file_path: str) -> list[ParsedAssayRow]:
    """Parse and validate an assay CSV into ordered rows.

    Raises:
        AssayCSVError: On unreadable files, missing required columns, an empty
            data section, or any per-row validation failure.
    """
    try:
        frame = pd.read_csv(file_path, encoding="utf-8-sig", dtype=str, keep_default_na=False)
    except (ValueError, pd.errors.ParserError) as exc:
        raise AssayCSVError(f"Could not read assay CSV: {exc}") from exc

    frame.columns = [str(column).strip() for column in frame.columns]
    columns = set(frame.columns)
    _require_columns(columns)
    if frame.empty:
        raise AssayCSVError("Assay CSV contains no data rows")

    rows: list[ParsedAssayRow] = []
    for offset, record in enumerate(frame.to_dict(orient="records")):
        # Header occupies line 1, so the first data row is line 2.
        rows.append(_parse_row(record, columns, row_number=offset + 2))
    return rows


def summarize_assay_csv(file_path: str) -> dict[str, object]:
    """Validate an assay CSV and return a lightweight upload summary."""
    frame = pd.read_csv(file_path, encoding="utf-8-sig", dtype=str, keep_default_na=False)
    original_columns = [str(column).strip() for column in frame.columns]
    rows = parse_assay_csv(file_path)
    sample_codes = {row.sample_code for row in rows}
    return {
        "total_rows": len(rows),
        "original_columns": original_columns,
        "sample_count": len(sample_codes),
        "result_count": len(rows),
    }
