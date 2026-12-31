"""Strict tokenization and width checks for delimited records."""

import csv
from collections.abc import Iterator, Sequence

from app.core.layout_profile.grammar import MAX_COLUMNS, UnreadRows
from app.core.layout_profile.refusal import (
    LAYOUT_UNREAD_TEXT_ABSENT,
    LayoutRefusal,
    bound_refusal,
    echo,
)
from app.core.parse_refusal_codes import CSV_PARSE_INVALID


def check_width(cells: Sequence[str], index: int) -> None:
    if len(cells) > MAX_COLUMNS:
        raise bound_refusal("columns", MAX_COLUMNS, len(cells), row=index + 1)


def data_rows(
    lines: list[str],
    start: int,
    delimiter: str,
    width: int,
    end: int | None = None,
    records: UnreadRows | None = None,
) -> Iterator[tuple[int, list[str] | None]]:
    """Yield each row index from ``start`` to ``end`` with its cells, or None for a blank row.

    Raises:
        LayoutRefusal: ``csv_parse_invalid`` when a row does not tokenize, a quoted field
            spans lines, or a non-blank row's field count differs from the header's.
    """
    reader = csv.reader(iter(lines[start:end]), delimiter=delimiter, strict=True)
    index = start - 1
    measured = False
    while True:
        consumed = reader.line_num
        try:
            cells = next(reader)
        except StopIteration:
            break
        except csv.Error as exc:
            raise LayoutRefusal(
                CSV_PARSE_INVALID,
                f"Row {index + 2} does not tokenize: {exc}",
                {"failure": "tokenize", "row": index + 2, "detail": echo(str(exc))},
            ) from exc
        index += 1
        if reader.line_num - consumed != 1:
            raise LayoutRefusal(
                CSV_PARSE_INVALID,
                f"Row {index + 1} holds a quoted field that spans lines",
                {"failure": "line_break_in_field", "row": index + 1},
            )
        check_width(cells, index)
        if all(not cell.strip() for cell in cells):
            yield index, None
            continue
        if records is not None and records.reading is not None:
            kind = cells[records.column].strip() if records.column < len(cells) else ""
            if records.holds(kind):
                yield index, cells
                continue
            if kind != records.reading:
                raise LayoutRefusal(
                    CSV_PARSE_INVALID,
                    f"Row {index + 1} has undeclared record type {echo(kind)!r}",
                    {"failure": "record_type", "row": index + 1, "value": echo(kind)},
                )
            measured = True
        if len(cells) != width:
            raise LayoutRefusal(
                CSV_PARSE_INVALID,
                f"Row {index + 1} has {len(cells)} fields; the header has {width}",
                {
                    "failure": "field_count",
                    "row": index + 1,
                    "fields": len(cells),
                    "header_fields": width,
                },
            )
        yield index, cells
    if records and records.reading is not None and not measured:
        raise LayoutRefusal(
            LAYOUT_UNREAD_TEXT_ABSENT,
            f"No measurement has type {records.reading!r}",
            {"column_position": records.column, "text": records.reading, "reading": True},
        )
