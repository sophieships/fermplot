"""Safe causes for a file refused at the blocks its layout profile stacks in it."""

from __future__ import annotations

from collections.abc import Callable, Mapping

from app.core.layout_profile.refusal import listed_rows

BLOCK_FAILURE_MESSAGES: Mapping[str, str] = {
    "layout_block_absent": "The file lacks a block its layout profile declares.",
    "layout_block_repeated": "The file marks a block its layout profile reads more than once.",
    "layout_block_undeclared": "The file holds a block its layout profile does not declare.",
}


def block_message(
    code: str, detail: Mapping[str, object], quoted: Callable[[object], str]
) -> str | None:
    """Name the line, marker or rows a file was refused at under its profile's blocks."""
    marker, row, first_row = detail.get("marker"), detail.get("row"), detail.get("first_row")
    rows, count = detail.get("rows"), detail.get("row_count")
    if code == "layout_block_undeclared" and row is not None:
        return (
            f"Row {row} starts a block, {quoted(detail.get('value', ''))}, that the layout "
            "profile does not declare."
        )
    if code == "layout_several_series" and first_row is not None and "column" not in detail:
        return (
            f"Row {row} starts the block of series {quoted(detail.get('value', ''))} after "
            f"series {quoted(detail.get('first_value', ''))} from row {first_row}, and the "
            "layout profile selects none."
        )
    if marker is None:
        return None
    if code == "layout_block_absent":
        return f"No line of the file marks the block {quoted(marker)}."
    if code == "layout_block_repeated" and isinstance(rows, list) and len(rows) > 1:
        total = count if isinstance(count, int) else len(rows)
        return f"Rows {listed_rows(rows, total)} mark the block {quoted(marker)}."
    if code == "layout_header_not_found":
        return f"No row of the block {quoted(marker)} matches the layout profile's header."
    return None
