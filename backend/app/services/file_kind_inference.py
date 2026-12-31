"""Infer how an upload should be read from its CSV header, using each parser's own rules."""

from __future__ import annotations

import csv
import io

from pydantic import BaseModel, Field

from app.core.cedex_bio_ht import CedexBioHtReader
from app.core.clock import utc_now
from app.core.csv_processor import TIME_HOURS_HEADER, TIMESTAMP_HEADER
from app.core.layout_profile import LayoutRefusal, needs_layout_review, outside_window
from app.core.nucleoview import NucleoViewReader
from app.core.source_interpretation import SourceKind
from app.core.strict_timestamp import TimestampParseError, parse_iso, place_timestamp
from app.core.vi_cell_xr import ViCellXrReader
from app.schemas.assay_reader_keys import AssayReaderName
from app.services.assay_csv_header import header_has_assay_columns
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
    if "\x00" in text or "\ufffd" in text:
        return None
    first, header = _header_rows(text)
    is_timeseries = header is not None and any(
        TIME_HOURS_HEADER.search(cell) or TIMESTAMP_HEADER.search(cell) for cell in header
    )
    is_assay = first is not None and _is_assay_header(first)
    if is_timeseries == is_assay:
        return None
    if (
        is_timeseries
        and header is not None
        and (needs_layout_review(header, text) or _review_clock(text, header))
    ):
        return None
    return "timeseries" if is_timeseries else "assay"


def infer_reader(data: bytes) -> tuple[AssayReaderName | None, bool]:
    """Return the analyzer named in the sample and whether its reader accepts it."""
    name: AssayReaderName
    first = data.removeprefix(b"\xef\xbb\xbf").partition(b"\n")[0]
    if b"CEDEX BIO HT" in first and b"#ARC-FILE#" in first:
        name, reader = "cedex_bio_ht", CedexBioHtReader
    elif first.startswith(b"Vi-CELL XR"):
        name, reader = "vi_cell_xr", ViCellXrReader
    elif b"NucleoView NC-200" in data:
        name, reader = "nucleoview", NucleoViewReader
    else:
        return None, False
    try:
        if len(data) == FILE_KIND_SAMPLE_BYTES:
            data = data[: max(data.rfind(b"\n"), data.rfind(b"\r")) + 1]
        return name, bool(reader.keys(data))
    except LayoutRefusal:
        return name, False


FILE_KIND_SAMPLE_BYTES = 64 * 1024
REACTOR_TERMS = (
    "br",
    "r",
    "v",
    "f",
    "run",
    "vessel",
    "reactor",
    "bioreactor",
    "fermenter",
    "tank",
    "ferm",
    "unit",
)


class FileKindInference(BaseModel):
    """The file kind a CSV header identifies, or None when the person has to choose."""

    file_kind: SourceKind | None
    reader: AssayReaderName | None = Field(default=None, exclude_if=lambda value: value is None)
    suggestion: AssayReaderName | None = Field(default=None, exclude_if=lambda value: value is None)


def infer_upload(data: bytes) -> FileKindInference:
    reader, accepted = infer_reader(data)
    if reader is not None:
        return FileKindInference(
            file_kind=None,
            reader=reader if accepted else None,
            suggestion=None if accepted else reader,
        )
    text = data.decode("utf-8-sig", errors="replace")
    return FileKindInference(file_kind=infer_file_kind(text))
