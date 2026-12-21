"""The coded refusal a layout profile or a file read under one raises, and its codes."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.kernel.refusals import CodedError

ECHO_CHARS = 200
REPORTED_ROW_LIMIT = 20

LAYOUT_PROFILE_INVALID = "layout_profile_invalid"
LAYOUT_BOUND_EXCEEDED = "layout_bound_exceeded"
LAYOUT_HEADER_NOT_FOUND = "layout_header_not_found"
LAYOUT_HEADER_CELL_UNNAMED = "layout_header_cell_unnamed"
LAYOUT_HEADER_REPEATED = "layout_header_repeated"
LAYOUT_HEADER_ROW_OUT_OF_RANGE = "layout_header_row_out_of_range"
LAYOUT_ELAPSED_HMS_INVALID = "layout_elapsed_hms_invalid"
LAYOUT_IDENTIFIER_CHANGED = "layout_identifier_changed"
LAYOUT_SEVERAL_SERIES = "layout_several_series"
LAYOUT_SERIES_KEY_MISSING = "layout_series_key_missing"
LAYOUT_TAG_MISSING = "layout_tag_missing"
LAYOUT_UNREAD_TEXT_ABSENT = "layout_unread_text_absent"
LAYOUT_SAMPLE_CODE_MISSING = "layout_sample_code_missing"
LAYOUT_UNIT_MISSING = "layout_unit_missing"
LAYOUT_UNIT_CONFLICT = "layout_unit_conflict"
CHANNEL_RULE_SETPOINT_MISMATCH = "channel_rule_setpoint_mismatch"
LAYOUT_NOT_TABULAR = "layout_not_tabular"
LAYOUT_ANSWER_INVALID = "layout_answer_invalid"
LAYOUT_ANSWER_UNREADABLE = "layout_answer_unreadable"
LAYOUT_WORKBOOK_INVALID = "layout_workbook_invalid"
LAYOUT_SHEET_NOT_FOUND = "layout_sheet_not_found"
LAYOUT_SHEET_TRANSPOSED = "layout_sheet_transposed"
LAYOUT_MERGED_DATA_CELL = "layout_merged_data_cell"
LAYOUT_CELL_OUTSIDE_TABLE = "layout_cell_outside_table"
LAYOUT_FORMULA_UNCACHED = "layout_formula_uncached"
LAYOUT_CELL_ERROR = "layout_cell_error"
LAYOUT_CELL_TYPE_MISMATCH = "layout_cell_type_mismatch"
LAYOUT_DISPLAY_SCALED = "layout_display_scaled"
LAYOUT_WORKBOOK_FORMAT_UNSUPPORTED = "layout_workbook_format_unsupported"
LAYOUT_WORKBOOK_PROFILE_REQUIRED = "layout_workbook_profile_required"
LAYOUT_CONTAINER_MISMATCH = "layout_container_mismatch"
LAYOUT_BLOCK_UNDECLARED = "layout_block_undeclared"
LAYOUT_BLOCK_ABSENT = "layout_block_absent"
LAYOUT_BLOCK_REPEATED = "layout_block_repeated"


class LayoutRefusal(CodedError, ValueError):
    """A profile, or a file read under one, that the executor refuses as a whole."""

    def __init__(self, code: str, message: str, context: dict[str, Any]) -> None:
        super().__init__(message, code=code, context=context)


def echo(text: str) -> str:
    """Return file or profile text cut to the length a refusal may repeat."""
    return text[:ECHO_CHARS]


def listed_rows(rows: Sequence[int], count: int) -> str:
    """Return one-based rows as prose, and how many of ``count`` rows the list leaves out."""
    named = [str(row) for row in rows]
    if count > len(named):
        return f"{', '.join(named)} and {count - len(named)} more"
    return f"{', '.join(named[:-1])} and {named[-1]}"


def repeated_header(indices: Sequence[int], sheet: str | None = None) -> LayoutRefusal:
    """Refuse a file that holds the profile's header at more than one row, naming the rows."""
    rows = [index + 1 for index in indices[:REPORTED_ROW_LIMIT]]
    where = "" if sheet is None else f" of sheet {sheet!r}"
    located = {} if sheet is None else {"sheet": sheet}
    return LayoutRefusal(
        LAYOUT_HEADER_REPEATED,
        f"Rows {listed_rows(rows, len(indices))}{where} hold the profile's header",
        {**located, "rows": rows, "row_count": len(indices)},
    )


def bound_refusal(bound: str, limit: int, found: int, **extra: object) -> LayoutRefusal:
    """Refuse a file that exceeds one of the executor's fixed bounds."""
    return LayoutRefusal(
        LAYOUT_BOUND_EXCEEDED,
        f"The file exceeds the {bound} bound: {found} is over the limit of {limit}",
        {"bound": bound, "limit": limit, "found": found, **extra},
    )


def cell_refusal(
    code: str,
    rule: str,
    *,
    row_index: int,
    column: str,
    column_position: int,
    field: str,
    text: str,
    cell: str | None = None,
    **extra: object,
) -> LayoutRefusal:
    """Refuse the file at one cell, named by its line or sheet cell, header text and source text."""
    shown = echo(text)
    where = f"Row {row_index + 1}" if cell is None else f"Cell {cell}"
    located = {} if cell is None else {"cell": cell}
    return LayoutRefusal(
        code,
        f"{where}, column {echo(column)!r}: {field} {shown!r} {rule}",
        {
            **located,
            "row": row_index + 1,
            "row_index": row_index,
            "column": echo(column),
            "column_position": column_position,
            "field": field,
            "value": shown,
            "rule": rule,
            **extra,
        },
    )


def unnamed_cell(index: int, cells: list[str], width: int, **within: object) -> LayoutRefusal:
    return LayoutRefusal(
        LAYOUT_HEADER_CELL_UNNAMED,
        f"Row {index + 1} starts with the profile's header, but header cell "
        f"{width + 1} ({echo(cells[width])!r}) is not named in it",
        {
            "row": index + 1,
            "row_index": index,
            "column_position": width,
            "value": echo(cells[width]),
            "header_cells": len(cells),
            "profile_cells": width,
            **within,
        },
    )
