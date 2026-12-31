"""Event tables use the layout reader's tag for the label and series key for the run."""

from dataclasses import dataclass
from datetime import date
from typing import Literal

from pydantic import Field

from app.core.layout_profile.cells import TIMESTAMP_PATTERNS, CellRejected, When
from app.core.layout_profile.columns import (
    Column,
    ElapsedDate,
    NumberFormat,
    SeriesKeyColumn,
    TagColumn,
    TimeColumn,
    TimeEncoding,
    Timestamp,
    UnreadColumn,
)
from app.core.layout_profile.executor import read_file
from app.core.layout_profile.grammar import (
    MAX_COLUMNS,
    Container,
    Header,
    TableLayout,
    WorkbookContainer,
)
from app.core.layout_profile.grammar_model import GrammarModel
from app.core.layout_profile.refusal import LAYOUT_PROFILE_INVALID, LayoutRefusal, bound_refusal
from app.core.layout_profile.sniff import header_row_refusal, read_sheet
from app.core.layout_profile.time_typing import decisive_date_order
from app.core.layout_profile.units import check_time_units
from app.core.layout_profile.workbook_cells import cell_text, cell_time, shown
from app.core.layout_profile.workbook_survey import SheetCells
from app.core.layout_profile.xlsx_grid import Grids
from app.core.run_event_limits import EVENT_TS_RAW_MAX, EVENT_TYPE_MAX


class EventColumns(GrammarModel):
    time: int = Field(ge=0)
    label: int = Field(ge=0)
    run: int | None = Field(default=None, ge=0)
    clock: TimeEncoding
    decimal: Literal[".", ","] = "."


class EventProfile(TableLayout):
    target: Literal["events"] = "events"


@dataclass(frozen=True)
class EventRow:
    row: int
    run: str | None
    label: str
    raw: str
    when: When | None
    problem: str | None


@dataclass(frozen=True)
class EventTable:
    sheets: list[str]
    container: Container
    header: tuple[str, ...]

    def read(self, data: bytes, columns: EventColumns, timezone: str | None) -> list[EventRow]:
        if len(self.header) > MAX_COLUMNS:
            raise bound_refusal("columns", MAX_COLUMNS, len(self.header))
        roles: dict[int, Column] = {
            columns.time: TimeColumn(role="time", time=columns.clock),
            columns.label: TagColumn(role="tag"),
        }
        if columns.run is not None:
            roles[columns.run] = SeriesKeyColumn(role="series_key")
        if len(roles) != 2 + (columns.run is not None) or any(
            i >= len(self.header) or not self.header[i] for i in roles
        ):
            raise LayoutRefusal(LAYOUT_PROFILE_INVALID, "Choose distinct named columns.", {})
        unread = UnreadColumn(role="unread", reason="other")
        profile = EventProfile(
            grammar_version=1,
            container=self.container,
            header=Header(find=self.header),
            shape="long",
            units="in_header",
            number=NumberFormat(decimal=columns.decimal),
            columns=tuple(roles.get(i, unread) for i in range(len(self.header))),
        )
        table = read_file(data, profile)
        check_time_units(profile, table, [columns.time], frozenset())
        clock = columns.clock
        order = None
        if isinstance(clock, Timestamp | ElapsedDate) and clock.format != "iso8601":
            order = "day_first" if clock.format.startswith(("dd", "day")) else "month_first"
        excel_row = text_row = None
        rows = []
        for index, cells in table.rows(len(self.header), profile.outside_selection()):
            if cells is None:
                continue
            if len(rows) >= 5000:
                raise bound_refusal("event_rows", 5000, len(rows) + 1)
            run = None if columns.run is None else cell_text(cells[columns.run]).strip()
            label = cell_text(cells[columns.label])
            cell = cells[columns.time]
            raw = cell_text(cell)
            if order is not None:
                if isinstance(cell, str):
                    if TIMESTAMP_PATTERNS[order].fullmatch(raw.strip()):
                        text_row = index + 1
                    decisive = decisive_date_order((index, raw.strip()))
                    if decisive and decisive != order:
                        raise LayoutRefusal(
                            LAYOUT_PROFILE_INVALID,
                            f"Row {index + 1} requires {decisive.replace('_', ' ')} dates. "
                            "Check the date order for the entire column.",
                            {"row": index + 1},
                        )
                elif isinstance(cell.value, date):
                    excel_row = index + 1
                if excel_row is not None and text_row is not None:
                    raise LayoutRefusal(
                        LAYOUT_PROFILE_INVALID,
                        f"Row {excel_row} has an Excel date and row {text_row} has a text date. "
                        "Check the original dates and use all Excel dates or all text dates.",
                        {"rows": [excel_row, text_row]},
                    )
            when = problem = None
            if not label.strip():
                problem = "No event label"
            elif len(label) > EVENT_TYPE_MAX:
                problem = f"Shorten the label to {EVENT_TYPE_MAX} characters"
            elif len(raw) > EVENT_TS_RAW_MAX or not raw.strip():
                problem = f"Enter a time of up to {EVENT_TS_RAW_MAX} characters"
            else:
                try:
                    when = cell_time(
                        columns.clock,
                        cell,
                        decimal=columns.decimal,
                        zone=timezone,
                        row_number=index + 1,
                        column_name=self.header[columns.time],
                    )
                except CellRejected as exc:
                    problem = f"{self.header[columns.time]} {exc.rule}"
            rows.append(EventRow(index + 1, run, label, raw, when, problem))
        return rows


def event_table(data: bytes, sheet: str | None, header_row: int, *, workbook: bool) -> EventTable:
    if not workbook:
        table = read_sheet(data, header_row)
        return EventTable([], table.container, table.header)
    grids = Grids(data, sheet)
    names = [s.name for s in grids.sheets if s.kind == "worksheet"]
    if not names or (sheet is not None and sheet not in names):
        raise LayoutRefusal(LAYOUT_PROFILE_INVALID, "Choose an existing worksheet.", {})
    name = sheet or names[0]
    cells = SheetCells(grids.read(name))
    filled = cells.filled(header_row - 1)
    if not filled and sheet is not None:
        raise header_row_refusal(header_row, cells.height, name)
    header = tuple(shown(cells.value(header_row - 1, i)) for i in range(cells.width))
    container = WorkbookContainer(kind="workbook", sheet=name, header_rows=1)
    return EventTable(names, container, header)
