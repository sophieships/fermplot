"""Listing the series a file holds under a layout profile that selects none."""

from __future__ import annotations

from collections.abc import Collection
from concurrent.futures import CancelledError
from datetime import datetime
from threading import Event

from app.core.layout_profile.cells import CellRejected, clock_zone, is_missing, join_clock
from app.core.layout_profile.clock_review import RecordingClock
from app.core.layout_profile.columns import TimeColumn, Timestamp
from app.core.layout_profile.executor import _Execution, read_file
from app.core.layout_profile.grammar import LayoutProfile, WorkbookContainer
from app.core.layout_profile.refusal import LAYOUT_HEADER_NOT_FOUND, LayoutRefusal
from app.core.layout_profile.sample_groups import review_rows
from app.core.layout_profile.workbook_cells import cell_text, cell_time
from app.core.layout_profile.workbook_survey import survey_workbook
from app.core.strict_timestamp import ParsedTimestamp


def _worksheets(data: bytes, profile: LayoutProfile, stop: Event | None) -> list[tuple[str, int]]:
    assert profile.blocks is not None and isinstance(profile.container, WorkbookContainer)
    survey = survey_workbook(data, stop=stop)
    reference = survey.sheet(profile.container.sheet)
    expected = profile.blocks.markers()
    listed = []
    for sheet in survey.sheets:
        if sheet.name not in expected:
            continue
        table = sheet.primary
        if (
            reference is None
            or table is None
            or table.across
            or table.unnamed
            or table.header != profile.header.find
            or table.header_rows != profile.container.header_rows
            or sheet.signature != reference.signature
            or reference.primary is None
            or table.groups != reference.primary.groups
            or table.units != (profile.units == "row_below_header")
        ):
            raise LayoutRefusal(
                LAYOUT_HEADER_NOT_FOUND,
                f"Check the header and units on {sheet.name!r}.",
                {"sheet": sheet.name},
            )
        listed.append((sheet.name, table.readings))
    missing = sorted(expected - {name for name, _ in listed})
    if missing:
        raise LayoutRefusal(
            LAYOUT_HEADER_NOT_FOUND,
            f"Check the missing sheet {missing[0]!r}.",
            {"sheet": missing[0]},
        )
    return listed


def list_series(
    data: bytes,
    profile: LayoutProfile,
    read: Collection[str] = (),
    *,
    stop: Event | None = None,
    uploaded_at: datetime | None = None,
    timezone: str | None = None,
) -> list[tuple[str, int]]:
    """Return the series a file holds under a profile that selects none, with their row counts.

    The container's rules, the unread rows, the identifier columns and the series key are
    checked over every row. Before promotion, check the selected clocks and sample choices. A
    workbook's cell checks cover the cells a reading of a series in ``read`` reads, as a
    reading that selects one series leaves those of the others unchecked: under series labels
    not the time and value columns of the other series, under a series key not the other
    series' rows but their key and identifier cells. A series key counts the rows that name
    it; a label counts the rows in which any of its value columns holds content, an error
    value counting as content. Under blocks, each read block is a series and counts its data
    rows that hold a non-blank cell.

    Raises:
        LayoutRefusal: When the file, an unread text, a row's identifier or series key, or a
            workbook cell those checks cover, is refused.
    """
    if profile.blocks and profile.blocks.source == "sheets":
        return _worksheets(data, profile, stop)
    execution = _Execution(profile, read_file(data, profile), None)
    labels = profile.labels()
    counts = dict.fromkeys(labels.values(), 0)
    selected = (
        profile.outside_series(read) if read or uploaded_at is None else profile.outside_selection()
    )
    recording = RecordingClock(data, profile.clock_review, uploaded_at, timezone)
    clocks: dict[int, Timestamp] = {}
    if uploaded_at is not None:
        review_rows(profile, execution.table, execution.omissions, selected)
        clocks = {
            i: col.time
            for i, col in enumerate(profile.columns)
            if i not in selected.unread
            and isinstance(col, TimeColumn)
            and isinstance(col.time, Timestamp)
        }
    for index, cells in execution.table.rows(len(execution.find), selected):
        if stop and stop.is_set():
            raise CancelledError
        if cells is None or execution.unread_row(index, cells):
            continue
        key = execution.selection.series_key(index, cells)
        if key is not None:
            counts[key] = counts.get(key, 0) + 1
        if clocks and (selected.key is None or key in selected.series):
            for pos, encoding in clocks.items():
                cell = cells[pos]
                if encoding.clock_column is not None:
                    cell = join_clock(cell_text(cell), cell_text(cells[encoding.clock_column]))
                try:
                    stamp = cell_time(
                        encoding,
                        cell,
                        decimal=profile.number.decimal,
                        grouping=profile.number.grouping,
                        zone=clock_zone(encoding, execution.find, timezone),
                        row_number=index + 1,
                        column_name=execution.find[pos],
                    )
                except CellRejected:
                    continue
                if isinstance(stamp, ParsedTimestamp):
                    recording.place(stamp, index + 1, pos, key)
        filled = {
            label
            for position, label in labels.items()
            if not is_missing(cell_text(cells[position]), execution.missing)
            or execution.table.flagged(index, position)
        }
        for label in filled:
            counts[label] += 1
    execution.unread.require_texts()
    if profile.blocks is not None:
        return [(label, rows) for label, _, rows in execution.table.series_rows]
    return list(counts.items())
