"""The coded refusal a layout profile or a file read under one raises, and its codes."""

from __future__ import annotations

from typing import Any

from app.kernel.refusals import CodedError

ECHO_CHARS = 200

CSV_PARSE_INVALID = "csv_parse_invalid"
VALUE_NOT_NUMERIC = "value_not_numeric"
NON_FINITE_VALUE = "non_finite_value"
TIME_NOT_NUMERIC = "time_not_numeric"
TIME_MISSING = "time_missing"
CLOCK_RESTART = "clock_restart"
DUPLICATE_TIMESTAMP = "duplicate_timestamp"
LAYOUT_PROFILE_INVALID = "layout_profile_invalid"
LAYOUT_BOUND_EXCEEDED = "layout_bound_exceeded"
LAYOUT_HEADER_NOT_FOUND = "layout_header_not_found"
LAYOUT_HEADER_CELL_UNNAMED = "layout_header_cell_unnamed"
LAYOUT_ELAPSED_HMS_INVALID = "layout_elapsed_hms_invalid"
LAYOUT_IDENTIFIER_CHANGED = "layout_identifier_changed"
LAYOUT_SEVERAL_SERIES = "layout_several_series"
LAYOUT_SERIES_KEY_MISSING = "layout_series_key_missing"
LAYOUT_SERIES_NOT_FOUND = "layout_series_not_found"
LAYOUT_TAG_MISSING = "layout_tag_missing"
LAYOUT_UNIT_CHANGED = "layout_unit_changed"


class LayoutRefusal(CodedError, ValueError):
    """A profile, or a file read under one, that the executor refuses as a whole."""

    def __init__(self, code: str, message: str, context: dict[str, Any]) -> None:
        super().__init__(message, code=code, context=context)


def echo(text: str) -> str:
    """Return file or profile text cut to the length a refusal may repeat."""
    return text[:ECHO_CHARS]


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
    **extra: object,
) -> LayoutRefusal:
    """Refuse the file at one cell, named by its line, header text and source text."""
    shown = echo(text)
    return LayoutRefusal(
        code,
        f"Row {row_index + 1}, column {echo(column)!r}: {field} {shown!r} {rule}",
        {
            "row": row_index + 1,
            "row_index": row_index,
            "column": echo(column),
            "column_position": column_position,
            "field": field,
            "value": shown,
            **extra,
        },
    )
