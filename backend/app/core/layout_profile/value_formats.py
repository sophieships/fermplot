"""Check all selected cells before interpreting decimal groups or percent units."""

from typing import Any

from app.core.layout_profile.cells import is_missing, trailing_unit
from app.core.layout_profile.column_names import STATE_NAME
from app.core.layout_profile.columns import ElapsedHms, TimeColumn
from app.core.layout_profile.container import Table
from app.core.layout_profile.grammar import LayoutProfile
from app.core.layout_profile.numbers import number_formats
from app.core.layout_profile.proposal import Cell
from app.core.layout_profile.refusal import cell_refusal
from app.core.layout_profile.sections import names_clock
from app.core.layout_profile.sniff import Sheet
from app.core.layout_profile.time_typing import Cells, elapsed_parts
from app.core.layout_profile.workbook import SheetTable
from app.core.layout_profile.workbook_cells import Typed

EXTRA_REASONS = {
    "flag": "is a flag",
    "side": "belongs to a side table",
    "labview_comment": "is a LabVIEW comment",
}


def percent_fields(
    profile: LayoutProfile, table: Table | SheetTable, missing: frozenset[str]
) -> set[tuple[int, str]]:
    number = profile.number
    positions = set(profile.positions("value")) | set(profile.positions("analyte"))
    clock_widths: dict[int, set[int]] = {
        p: set()
        for p, c in enumerate(profile.columns)
        if isinstance(c, TimeColumn)
        and isinstance(c.time, ElapsedHms)
        and c.time.minutes_first is None
    }
    if not number.grouping and not clock_widths:
        if isinstance(table, Table):
            if not any("%" in line for line in table.lines):
                return set()
        elif not any(col - table.left in positions for row, col in table.facts.shown) and not any(
            isinstance(value, str) and value.rstrip().endswith("%")
            for row in table.grid
            for value in row
        ):
            return set()
    percents: set[tuple[int, str]] = set()
    find = profile.read_header()
    unread = profile.outside_selection()
    positions -= unread.unread
    tag = next(iter(profile.positions("tag")), None)
    scan = positions | set(profile.positions("time"))
    for index, row in table.rows(len(find), unread):
        if (
            row is None
            or profile.unread_rows
            and any(r.holds(str(row[r.column])) for r in profile.unread_rows.rules())
        ):
            continue
        if (
            unread.key is not None
            and profile.series is not None
            and str(row[unread.key]).strip() != profile.series.select
        ):
            continue
        for position in scan:
            cell = row[position]
            if isinstance(cell, Typed):
                percent = cell.percent_format is not None
            else:
                if is_missing(cell, missing):
                    continue
                if position in clock_widths and (width := elapsed_parts(cell)):
                    widths = clock_widths[position]
                    widths.add(width)
                    if len(widths) > 1:
                        raise cell_refusal(
                            "layout_elapsed_hms_invalid",
                            "mixes two- and three-part times. Review the two-part times",
                            row_index=index,
                            column=find[position],
                            column_position=position,
                            field="time_hours",
                            text=cell,
                            **table.where(index, position),
                        )
                percent = cell.rstrip().endswith("%")
                if number.grouping and ("." in cell or "," in cell):
                    comma, point = number_formats(cell)
                    if comma != point and comma != (number.decimal == ","):
                        raise cell_refusal(
                            "number_group_ambiguous",
                            "contradicts the saved decimal separator. Review the layout again",
                            row_index=index,
                            column=find[position],
                            column_position=position,
                            field="value",
                            text=cell,
                            **table.where(index, position),
                        )
            if percent and position in positions:
                percents.add((position, "" if tag is None else str(row[tag]).strip()))
    return percents


def unread_values(find: tuple[str, ...], filled: list[Cells]) -> dict[int, dict[str, Any]]:
    side = next(
        (
            p
            for p, header in enumerate(find)
            if p
            and not header
            and not filled[p]
            and not any(names_clock(name) for name in find[p + 1 :])
        ),
        len(find),
    )
    return {
        p: {"role": "unread", "reason": "side" if p > side else "flag"}
        for p, cells in enumerate(filled)
        if p > side
        or cells
        and not STATE_NAME.fullmatch(find[p])
        and all(text.casefold() in {"true", "false", "on", "off"} for _, text in cells)
    }


def draft_units(
    sheet: Sheet,
    find: tuple[str, ...],
    long: bool,
    fields: dict[str, Any],
    evidence: dict[str, tuple[Cell, ...]],
) -> None:
    line = sheet.header_index + 1
    if long:
        fields["units"] = "none"
    elif sheet.units is not None:
        fields["units"] = "row_below_header"
        units = enumerate(sheet.units)
        evidence["units"] = tuple(Cell(line + 1, p, t) for p, t in units if t.strip())
    else:
        bracketed = [p for p, header in enumerate(find) if trailing_unit(header) is not None]
        fields["units"] = "in_header" if bracketed else "none"
        evidence["units"] = tuple(Cell(line, p, find[p]) for p in bracketed)
