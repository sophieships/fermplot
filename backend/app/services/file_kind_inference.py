"""Infer how an upload should be read from its CSV header, using each parser's own rules."""

from __future__ import annotations

import csv
import io

from app.core.csv_processor import TIME_HOURS_HEADER, TIMESTAMP_HEADER
from app.core.source_interpretation import SourceKind
from app.services.assay_csv import header_has_assay_columns
from app.services.csv_reader import CsvStructureError, normalize_headers


def _first_row(text: str) -> list[str] | None:
    """Return the first CSV record of ``text``, or None when it has none or is not CSV."""
    try:
        return next(csv.reader(io.StringIO(text, newline="")), None)
    except csv.Error:
        return None


def _is_assay_header(row: list[str]) -> bool:
    """Return whether the assay parser would accept this header."""
    try:
        columns = normalize_headers(row)
    except CsvStructureError:
        return False
    return header_has_assay_columns({field.normalized_name for field in columns})


def infer_file_kind(text: str) -> SourceKind | None:
    """Return the one file kind whose parser the header of ``text`` fits, else None.

    A header that fits both parsers, or neither, identifies no kind: the person chooses.
    """
    row = _first_row(text)
    if not row:
        return None
    is_timeseries = any(
        TIME_HOURS_HEADER.search(cell) or TIMESTAMP_HEADER.search(cell) for cell in row
    )
    is_assay = _is_assay_header(row)
    if is_timeseries == is_assay:
        return None
    return "timeseries" if is_timeseries else "assay"
