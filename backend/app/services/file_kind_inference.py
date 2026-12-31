"""Infer how an upload should be read from its CSV header, using each parser's own rules."""

from __future__ import annotations

import csv
import io

from app.core.clock import utc_now
from app.core.csv_processor import TIME_HOURS_HEADER, TIMESTAMP_HEADER
from app.core.layout_profile import outside_window
from app.core.source_interpretation import SourceKind
from app.core.strict_timestamp import TimestampParseError, parse_iso, place_timestamp
from app.services.assay_csv import header_has_assay_columns
from app.services.csv_reader import CsvStructureError, normalize_headers


def _header_rows(text: str) -> tuple[list[str] | None, list[str] | None]:
    """Return the first record and the first non-blank record, each only when it is complete.

    The assay reader takes the first record as its header; pandas, which reads time series,
    skips blank lines first. A record that runs to the end of a truncated sample is dropped,
    because its last cell may be cut short.
    """
    buffer = io.StringIO(text, newline="")
    reader = csv.reader(buffer)
    first: list[str] | None = None
    try:
        for row in reader:
            if text[buffer.tell() - 1] not in "\r\n":
                return first, None
            if first is None:
                first = row
            if any(cell.strip() for cell in row):
                return first, row
    except csv.Error:
        return first, None
    return first, None


def _is_assay_header(row: list[str]) -> bool:
    """Return whether the assay parser would accept this header."""
    try:
        columns = normalize_headers(row)
    except CsvStructureError:
        return False
    return header_has_assay_columns({field.normalized_name for field in columns})


def _review_clock(text: str, header: list[str]) -> bool:
    """Route timestamp samples that need a decision to the reviewed reader."""
    clocks = [index for index, name in enumerate(header) if TIMESTAMP_HEADER.search(name)]
    if not clocks:
        return False
    uploaded_at = utc_now()
    rows = csv.reader(io.StringIO(text, newline=""))
    try:
        next(row for row in rows if any(cell.strip() for cell in row))
        for row in rows:
            for index in clocks:
                if index >= len(row) or not (raw := row[index].strip()):
                    continue
                name = header[index]
                parsed = parse_iso(raw, row_number=rows.line_num, column_name=name)
                stamp = place_timestamp(
                    parsed, "UTC", raw=raw, row_number=rows.line_num, column_name=name
                )
                if outside_window(stamp, uploaded_at):
                    return True
    except (TimestampParseError, csv.Error):
        return True
    return False


def infer_file_kind(text: str) -> SourceKind | None:
    """Return the one file kind whose parser the header of ``text`` fits, else None.

    A header that fits both parsers, or neither, identifies no kind: the person chooses.
    """
    first, header = _header_rows(text)
    is_timeseries = header is not None and any(
        TIME_HOURS_HEADER.search(cell) or TIMESTAMP_HEADER.search(cell) for cell in header
    )
    is_assay = first is not None and _is_assay_header(first)
    if is_timeseries == is_assay:
        return None
    if is_timeseries and header and _review_clock(text, header):
        return None
    return "timeseries" if is_timeseries else "assay"
