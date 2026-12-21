"""Safe causes for a workbook read refused at a sheet cell, a merged range or a bound."""

from __future__ import annotations

from collections.abc import Callable, Mapping

_COUNTS = {
    "members": "parts",
    "depth": "levels of nesting",
    "sheets": "sheets",
    "relationships": "relationships",
    "defined_names": "defined names",
    "number_formats": "number formats",
    "format_chars": "characters of number formats",
    "styles": "cell styles",
    "shared_strings": "shared strings",
    "rows": "rows",
    "cell_elements": "cells",
    "merges": "merged ranges",
    "column_spans": "column spans",
}


def workbook_message(
    code: str, detail: Mapping[str, object], quoted: Callable[[object], str]
) -> str | None:
    """Name the sheet cell, range or bound a workbook read refused the file at."""
    cell, value = detail.get("cell"), quoted(detail.get("value", ""))
    found, limit = detail.get("found"), detail.get("limit")
    sheet = quoted(detail.get("sheet", ""))
    if code == "duplicate_timestamp" and detail.get("excel_rounding"):
        return (
            f"The Excel timestamps in rows {detail['previous_row']} and {detail['row']} "
            f"are less than 1 millisecond apart. They round to the same time for "
            f"{quoted(detail['channel'])}. Export the timestamps as CSV or ISO-8601 text "
            "to keep the difference."
        )
    named = {
        "layout_cell_outside_table": f"Cell {cell} holds {value}, outside the profile's columns.",
        "layout_header_cell_unnamed": f"Cell {cell} holds {value} beside the profile's header.",
        "layout_merged_data_cell": (
            f"Cell {cell} is merged over {detail.get('range')}, among the readings."
        ),
        "layout_sheet_transposed": (
            f"Sheet {sheet} holds the profile's header down a column from {cell}."
        ),
        "non_finite_value": f"Cell {cell}: {value} {detail.get('rule')}.",
    }
    if code in named and cell is not None and "column" not in detail:
        return named[code]
    if code == "layout_sheet_not_found" and "sheets" in detail:
        return f"The workbook has no worksheet named {sheet}."
    if code == "layout_workbook_invalid" and detail.get("failure") == "dtd":
        return "The workbook declares a DTD, which is never read."
    if code == "layout_workbook_invalid" and detail.get("failure") == "nul_character":
        return f"Cell {cell} holds a NUL character, which no stored text can."
    if code != "layout_bound_exceeded":
        return None
    bound = str(detail.get("bound"))
    sizes = {
        "directory_bytes": f"The workbook's list of parts is over {limit} bytes.",
        "member_bytes": f"A part of the workbook expands past {limit} bytes.",
        "read_bytes": f"The workbook expands past {limit} bytes.",
        "cells": f"Sheet {sheet} spans {found} cells, over the limit of {limit}.",
        "merged_cells": f"Sheet {sheet} merges more than {limit} cells into its header rows.",
        "shared_text": f"Sheet {sheet} repeats more than {limit} characters of shared text.",
    }
    where = "The workbook" if "sheet" not in detail else f"Sheet {sheet}"
    noun = _COUNTS.get(bound)
    return sizes.get(bound) or (noun and f"{where} has more than {limit} {noun}.")
