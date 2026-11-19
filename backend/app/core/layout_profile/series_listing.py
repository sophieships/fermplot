"""Listing the series a file holds under a layout profile that selects none."""

from __future__ import annotations

from app.core.layout_profile.cells import is_missing
from app.core.layout_profile.executor import _Execution, read_file
from app.core.layout_profile.grammar import LayoutProfile
from app.core.layout_profile.workbook_cells import cell_text


def list_series(data: bytes, profile: LayoutProfile) -> list[tuple[str, int]]:
    """Return the series a file holds under a profile that selects none, with their row counts.

    The container's rules, the unread rows, the identifier columns and the series key are
    checked over every row, as the executor checks them; no time or value cell is read. A
    series key counts the rows that name it; a label counts the rows in which any of its value
    columns holds content.

    Raises:
        LayoutRefusal: When the file, an unread text, or a row's identifier or series key, is
            refused.
    """
    execution = _Execution(profile, read_file(data, profile), None)
    labels = profile.labels()
    counts = dict.fromkeys(labels.values(), 0)
    for index, cells in execution.table.rows(len(execution.find)):
        if cells is None or execution.unread.holds(index, cells):
            continue
        key = execution.series_key(index, cells)
        if key is not None:
            counts[key] = counts.get(key, 0) + 1
        filled = {
            label
            for position, label in labels.items()
            if not is_missing(cell_text(cells[position]), execution.missing)
        }
        for label in filled:
            counts[label] += 1
    execution.unread.require_texts()
    return list(counts.items())
