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
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from app.kernel.refusals import CodedError

BOM = "\ufeff"


class CsvStructureError(CodedError, ValueError):
    """A file whose header or record framing cannot be read at all.

    ``code`` is one of ``header_missing``, ``header_invalid``, ``header_empty``,
    ``header_duplicate``, ``row_invalid``, ``quote_unterminated`` or
    ``quote_misplaced``; the optional positions let a caller re-word the refusal in its
    own vocabulary.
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


class _FramedRecords:
    """Records of decoded text, refusing one that a stray quote may have extended.

    Without ``strict``, ``csv.reader`` lets the end of the file, or a quote on a later
    row, close a stray quote, and the rows between become text of one cell. ``strict``
    also refuses text after a closing quote, as in ``"5" tube``, so it applies only to a
    record that spans lines: on one line that text loses no row.
    """

    def __init__(self, text: str) -> None:
        self._exhausted = False
        self._record_lines: list[str] = []
        self._reader = csv.reader(self._lines(text))

    @property
    def line_num(self) -> int:
        """Return the physical line the last record ended on."""
        return self._reader.line_num

    def _lines(self, text: str) -> Iterator[str]:
        for line in io.StringIO(text, newline=""):
            self._record_lines.append(line)
            yield line
        self._exhausted = True

    def __iter__(self) -> Iterator[list[str]]:
        return self

    def __next__(self) -> list[str]:
        first_line = self._reader.line_num + 1
        self._record_lines.clear()
        cells = next(self._reader)
        # The reader asks for a line past the end inside a record only when a quote is open.
        if self._exhausted:
            raise CsvStructureError(
                "quote_unterminated",
                f"The record starting on row {first_line} has a quoted cell that never closes",
                row=first_line,
            )
        if len(self._record_lines) > 1:
            try:
                next(csv.reader(self._record_lines, strict=True))
            except csv.Error as exc:
                raise CsvStructureError(
                    "quote_misplaced",
                    f"The record starting on row {first_line} continues onto a later row and "
                    "has a missing or misplaced quote",
                    row=first_line,
                ) from exc
        return cells


def read_csv_document(text: str) -> CsvDocument:
    """Read decoded text into its normalized header and every non-blank record.

    A record is returned as the file's own cells against its physical line number; a
    row narrower or wider than the header is the caller's decision, not this reader's.

    Raises:
        CsvStructureError: The file has no header row, or the framing of the header or
            of some record is not valid CSV, such as a quoted cell that never closes or
            a record spanning lines with text after a closing quote.
    """
    reader = _FramedRecords(text)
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
