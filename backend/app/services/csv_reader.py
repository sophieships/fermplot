"""Read one decoded delimited file into normalized headers and physical-line records.

Every CSV parser in the product agrees on the same three structural decisions: the header
is normalized once (BOM, outer whitespace, case), an empty or repeated header name is
ambiguous and stops the read, and a record keeps the physical line number the person who
edits the file will see. Cell meaning, padding and per-row policy stay with the caller,
because an ingestion parser raises on the first bad row and a preview collects them all.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Sequence
from dataclasses import dataclass

from app.kernel.refusals import CodedError

BOM = "\ufeff"


class CsvStructureError(CodedError, ValueError):
    """A file whose header or record framing cannot be read at all.

    ``code`` is one of ``header_missing``, ``header_invalid``, ``header_empty``,
    ``header_duplicate`` or ``row_invalid``; the optional positions let a caller
    re-word the refusal in its own vocabulary.
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        name: str | None = None,
        position: int | None = None,
        first_position: int | None = None,
        row: int | None = None,
    ) -> None:
        super().__init__(message, code=code)
        self.name = name
        self.position = position
        self.first_position = first_position
        self.row = row


@dataclass(frozen=True)
class CsvHeaderField:
    """One header position, as the file wrote it and as the parser matches it."""

    original_name: str
    normalized_name: str


@dataclass(frozen=True)
class CsvDocument:
    """One structurally valid read: the header and every non-blank record after it."""

    header: tuple[CsvHeaderField, ...]
    records: tuple[tuple[int, list[str]], ...]

    @property
    def original_columns(self) -> tuple[str, ...]:
        """Return the header names as written, BOM and outer whitespace removed."""
        return tuple(field.original_name for field in self.header)

    @property
    def normalized_columns(self) -> tuple[str, ...]:
        """Return the case-folded header names a mapping and a required column match."""
        return tuple(field.normalized_name for field in self.header)


def normalize_headers(raw_columns: Sequence[str]) -> tuple[CsvHeaderField, ...]:
    """Normalize header names, refusing an empty or repeated one.

    Raises:
        CsvStructureError: A header is empty after normalization, or two headers
            normalize to the same name, so no row dictionary would be unambiguous.
    """
    fields: list[CsvHeaderField] = []
    positions: dict[str, int] = {}
    for position, raw_name in enumerate(raw_columns, start=1):
        original = raw_name.strip().lstrip(BOM).strip()
        normalized = original.casefold()
        if not normalized:
            raise CsvStructureError(
                "header_empty",
                f"Header column {position} is empty after normalization",
                position=position,
            )
        first_position = positions.get(normalized)
        if first_position is not None:
            raise CsvStructureError(
                "header_duplicate",
                f"Header {normalized!r} appears at columns {first_position} and {position}",
                name=normalized,
                position=position,
                first_position=first_position,
            )
        positions[normalized] = position
        fields.append(CsvHeaderField(original_name=original, normalized_name=normalized))
    return tuple(fields)


def read_csv_document(text: str) -> CsvDocument:
    """Read decoded text into its normalized header and every non-blank record.

    A record is returned as the file's own cells against its physical line number; a
    row narrower or wider than the header is the caller's decision, not this reader's.

    Raises:
        CsvStructureError: The file has no header row, or the framing of the header or
            of some record is not valid CSV.
    """
    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        raw_columns = next(reader)
    except StopIteration as exc:
        raise CsvStructureError("header_missing", "The file has no header row") from exc
    except csv.Error as exc:
        raise CsvStructureError("header_invalid", f"The header row is invalid: {exc}") from exc
    header = normalize_headers(raw_columns)
    records: list[tuple[int, list[str]]] = []
    try:
        for cells in reader:
            if len(cells) > len(header) or any(cell.strip() for cell in cells):
                records.append((reader.line_num, cells))
    except csv.Error as exc:
        raise CsvStructureError(
            "row_invalid", f"Row {reader.line_num} is invalid: {exc}", row=reader.line_num
        ) from exc
    return CsvDocument(header=header, records=tuple(records))
