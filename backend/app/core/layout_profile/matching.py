"""Matching a file to reviewed layouts: read exactly as one, or one with another set of columns."""

from __future__ import annotations

from collections.abc import Callable, Hashable, Iterator, Sequence
from dataclasses import dataclass, field
from functools import partial
from typing import Any

from app.core.layout_profile.adaptation import (
    Adaptation,
    adapt,
    only_clock_units_changed,
    settled_columns,
)
from app.core.layout_profile.container import (
    DELIMITERS,
    Table,
    decode,
    loose_cells,
    split_lines,
)
from app.core.layout_profile.executor import read_file
from app.core.layout_profile.fingerprint import fingerprint_layout, signature
from app.core.layout_profile.grammar import (
    DelimitedContainer,
    LayoutProfile,
    WorkbookContainer,
)
from app.core.layout_profile.label_review import changed_labels
from app.core.layout_profile.proposal import Proposal
from app.core.layout_profile.quality_proposal import quality_signal
from app.core.layout_profile.refusal import LayoutRefusal
from app.core.layout_profile.sniff import Sheet
from app.core.layout_profile.workbook import SheetTable
from app.core.layout_profile.workbook_cells import cell_text
from app.core.layout_profile.workbook_survey import Survey
from app.core.layout_profile.xlsx_grid import Grid, read_grid
from app.core.layout_profile.xlsx_parts import Parts

Signature = dict[str, Any]


@dataclass(frozen=True)
class Known[Key: Hashable]:
    """A reviewed layout a file is compared with.

    Attributes:
        key: What the caller names the layout by.
        layout: The reviewed layout profile.
        fingerprint: The fingerprint of the example file it was reviewed on.
    """

    key: Key
    layout: LayoutProfile
    fingerprint: str


@dataclass(frozen=True)
class Matches[Key: Hashable]:
    """The reviewed layouts a file matches.

    Attributes:
        exact: Each layout that reads the file to its own fingerprint, with that signature.
        partial: Each other layout whose decode facts read the drafted header row the
            same, which holds one of its time headers and one of its value headers.
    """

    exact: dict[Key, Signature] = field(default_factory=dict)
    partial: dict[Key, Adaptation] = field(default_factory=dict)


class _Text:
    """A delimited file's lines in each encoding it is read in, or None where it does not decode."""

    def __init__(self, data: bytes) -> None:
        self.data = data
        self._lines: dict[str, list[str] | None] = {}

    def lines(self, encoding: str) -> list[str] | None:
        """Return the file's lines decoded in ``encoding``, or None where it does not decode."""
        if encoding not in self._lines:
            try:
                self._lines[encoding] = split_lines(decode(self.data, encoding))
            except LayoutRefusal:
                self._lines[encoding] = None
        return self._lines[encoding]


def _trimmed(line: str, container: DelimitedContainer) -> tuple[str, ...]:
    return tuple(cell.strip() for cell in loose_cells(line, DELIMITERS[container.delimiter]))


def unreviewed_quality(layout: LayoutProfile, table: Table | SheetTable) -> bool:
    header = layout.read_header()

    def rows() -> Iterator[list[str]]:
        for _, cells in table.rows(len(header), layout.outside_selection()):
            if cells is not None:
                yield [cell_text(c) for c in cells]

    return layout.target == "timeseries" and (
        changed_labels(layout, rows()) or layout.quality is None and quality_signal(header, rows())
    )


def _confirmed[Key: Hashable](
    known: Known[Key], read: Callable[[], Table | SheetTable]
) -> Signature | None:
    try:
        table = read()
        if unreviewed_quality(known.layout, table):
            return None
    except LayoutRefusal:
        return None
    found = signature(known.layout, table.units, table.header_groups())
    return found if fingerprint_layout(found) == known.fingerprint else None


def _holding(
    lines: list[str], container: DelimitedContainer, wanted: set[tuple[str, ...]]
) -> set[tuple[str, ...]]:
    found: set[tuple[str, ...]] = set()
    for line in lines:
        cells = _trimmed(line, container)
        if cells in wanted:
            found.add(cells)
            if found == wanted:
                break
    return found


def _exact_delimited[Key: Hashable](
    data: bytes, text: _Text, known: Sequence[Known[Key]]
) -> dict[Key, Signature]:
    facts: dict[tuple[str, str], list[Known[Key]]] = {}
    for item in known:
        container = item.layout.container
        assert isinstance(container, DelimitedContainer)
        facts.setdefault((container.encoding, container.delimiter), []).append(item)
    exact: dict[Key, Signature] = {}
    for group in facts.values():
        container = group[0].layout.container
        assert isinstance(container, DelimitedContainer)
        lines = text.lines(container.encoding)
        if lines is None:
            continue
        found = _holding(lines, container, {item.layout.read_header() for item in group})
        for item in group:
            if item.layout.header.across is None and item.layout.read_header() not in found:
                continue
            found_signature = _confirmed(item, partial(read_file, data, item.layout))
            if found_signature is not None:
                exact[item.key] = found_signature
    return exact


class _Sheets:
    """A workbook's worksheets, each read once however many layouts name it."""

    def __init__(self, data: bytes) -> None:
        self.data = data
        self._grids: dict[str, tuple[Parts, Grid]] = {}

    def table(self, layout: LayoutProfile, container: WorkbookContainer) -> SheetTable:
        """Return the table a layout finds on its sheet, with every check the reader runs."""
        if container.sheet not in self._grids:
            self._grids[container.sheet] = read_grid(self.data, container.sheet)
        parts, grid = self._grids[container.sheet]
        return SheetTable(layout, container, parts, grid.rows, grid.offset, grid.merges)


def _exact_workbook[Key: Hashable](
    data: bytes, survey: Survey, known: Sequence[Known[Key]]
) -> dict[Key, Signature]:
    sheets = _Sheets(data)
    exact: dict[Key, Signature] = {}
    for item in known:
        container = item.layout.container
        assert isinstance(container, WorkbookContainer)
        sheet = survey.sheet(container.sheet)
        if sheet is None or not any(
            table.header_rows == container.header_rows
            and table.header == item.layout.header.find
            and table.across == (item.layout.header.across is not None)
            for table in sheet.candidates
        ):
            continue
        read = (
            partial(read_file, data, item.layout)
            if item.layout.header.across is not None
            else partial(sheets.table, item.layout, container)
        )
        found = _confirmed(item, read)
        if found is not None:
            exact[item.key] = found
    return exact


def _reads_draft[Key: Hashable](known: Known[Key], draft: Sheet, text: _Text | None) -> bool:
    container, drafted = known.layout.container, draft.container
    if known.layout.header.across != draft.across:
        return False
    if isinstance(container, WorkbookContainer) or isinstance(drafted, WorkbookContainer):
        return (
            isinstance(container, WorkbookContainer)
            and isinstance(drafted, WorkbookContainer)
            and container.header_rows == drafted.header_rows
        )
    if draft.across is not None:
        return container == drafted
    lines = None if text is None else text.lines(container.encoding)
    if lines is None or draft.header_index >= len(lines):
        return False
    return _trimmed(lines[draft.header_index], container) == draft.header


def _holds_a_reading(layout: LayoutProfile, header: Sequence[str]) -> bool:
    cells = set(header)
    times = {layout.header.find[position] for position in layout.positions("time")}
    measured = (*layout.positions("value"), *layout.positions("analyte"))
    values = {layout.header.find[position] for position in measured}
    return bool(cells & times) and bool(cells & values)


def match[Key: Hashable](
    data: bytes,
    known: Sequence[Known[Key]],
    *,
    survey: Survey | None = None,
    draft: Sheet | None = None,
    proposal: Proposal | None = None,
) -> Matches[Key]:
    """Return the reviewed layouts a file matches exactly, and those it matches in part.

    An exact match reads the file under the layout, with every container check, to the
    fingerprint of the example the layout was reviewed on. A workbook is read only where
    ``survey`` lists a table with the layout's header on the layout's sheet. A partial
    match needs the ``draft`` table and its ``proposal``: the layout adapted to the drafted
    header comes with it.
    """
    known = [item for item in known if not item.layout.positional()]
    delimited = [item for item in known if isinstance(item.layout.container, DelimitedContainer)]
    workbook = [item for item in known if isinstance(item.layout.container, WorkbookContainer)]
    text = _Text(data) if delimited else None
    exact = {} if text is None else _exact_delimited(data, text, delimited)
    if survey is not None:
        exact.update(_exact_workbook(data, survey, workbook))
    matches: Matches[Key] = Matches(exact=exact)
    if (
        draft is None
        or proposal is None
        or quality_signal(draft.header, (row for _, row in draft.all_rows()))
    ):
        return matches
    drafted = settled_columns(proposal)
    sheet = draft.container.sheet if isinstance(draft.container, WorkbookContainer) else None
    for item in known:
        if item.key in exact or item.layout.blocks or not _reads_draft(item, draft, text):
            continue
        same_clocks = only_clock_units_changed(item.layout, draft.header)
        if same_clocks or _holds_a_reading(item.layout, draft.header):
            adapted = adapt(
                item.layout,
                draft.header,
                drafted,
                sheet=sheet,
                units=draft.units,
                same_clocks=same_clocks,
            )
            if adapted.layout is None or not changed_labels(
                adapted.layout, (row for _, row in draft.all_rows())
            ):
                matches.partial[item.key] = adapted
    return matches
