"""Read only the declared schema's first row before assigning roles to its columns."""

from app.core.layout_profile.container import decode, loose_cells, split_lines
from app.core.layout_profile.xlsx_grid import Grids


def schema_header(
    data: bytes, *, workbook: bool, sheet: str | None
) -> tuple[list[str], str | None, list[str]]:
    """Return worksheet choices, selected sheet and trimmed header in physical order."""
    if workbook:
        grids = Grids(data, sheet)
        sheets = [entry.name for entry in grids.sheets if entry.kind == "worksheet"]
        if sheet is None and len(sheets) == 1:
            sheet = sheets[0]
        if sheet is None or sheet not in sheets:
            return sheets, None, []
        rows = grids.read(sheet).rows
        header = [cell.strip() if isinstance(cell, str) else "" for cell in rows[0]] if rows else []
        while header and not header[-1]:
            header.pop()
        return sheets, sheet, header
    lines = split_lines(decode(data, "utf-8"))
    return [], None, [name.strip() for name in loose_cells(lines[0], ",")] if lines else []
