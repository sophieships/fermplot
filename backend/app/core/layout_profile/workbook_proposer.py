"""Drafting a layout profile from one table of a workbook, and asking which table is meant."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import timedelta

from pydantic import ValidationError

from app.core.layout_profile.across import grid_matrix
from app.core.layout_profile.cells import trailing_unit
from app.core.layout_profile.columns import ElapsedHms, TimeEncoding, Timestamp
from app.core.layout_profile.grammar import WorkbookContainer
from app.core.layout_profile.numbers import number_formats
from app.core.layout_profile.proposal import Cell, Option, Proposal, Question, Table
from app.core.layout_profile.proposer import propose_sheet
from app.core.layout_profile.refusal import (
    LAYOUT_NOT_TABULAR,
    LAYOUT_SHEET_NOT_FOUND,
    LayoutRefusal,
    echo,
)
from app.core.layout_profile.sections import names_clock, sections
from app.core.layout_profile.sniff import Sheet, across_sheet, header_row_refusal
from app.core.layout_profile.time_typing import EVIDENCE_CELLS
from app.core.layout_profile.vessels import vessel_label
from app.core.layout_profile.workbook_cells import raw_text, shown
from app.core.layout_profile.workbook_headers import Candidate
from app.core.layout_profile.workbook_survey import SheetCells, SheetSurvey, Survey
from app.core.layout_profile.xlsx_bounds import invalid
from app.core.layout_profile.xlsx_grid import read_grid
from app.core.layout_profile.xlsx_parts import REPORTED_SHEET_LIMIT
from app.core.layout_profile.xlsx_sheet import SheetFacts, column_letters

_NO_SPAN = timedelta(0)


@dataclass(frozen=True)
class WorkbookDraft:
    """A draft profile for one table of a workbook.

    Attributes:
        sheet: The worksheet the table is on.
        candidate: Where the table stands on it.
        table: The table as the proposer read it.
        proposal: The draft, led by a ``table`` question when another table could be meant.
    """

    sheet: str
    candidate: Candidate
    table: Sheet
    proposal: Proposal


def _not_tabular(message: str, **context: object) -> LayoutRefusal:
    return LayoutRefusal(LAYOUT_NOT_TABULAR, message, {"reason": "no_header", **context})


def _sheet(survey: Survey, name: str | None, header_row: int | None) -> SheetSurvey:
    if name is None:
        found = survey.default()
        if found is None and header_row is not None:
            readable = (s for s in survey.sheets if s.kind == "worksheet" and s.refusal is None)
            found = next(readable, None)
        if found is None:
            for sheet in survey.sheets:
                refusal = sheet.refusal
                if refusal is not None and refusal.context.get("failure") == "sheet_name":
                    raise refusal
            raise _not_tabular("No sheet of the workbook holds a header above rows of readings")
        return found
    found = survey.sheet(name)
    if found is None:
        names = [echo(sheet.name) for sheet in survey.sheets[:REPORTED_SHEET_LIMIT]]
        raise LayoutRefusal(
            LAYOUT_SHEET_NOT_FOUND,
            f"The workbook has no sheet named {echo(name)!r}",
            {"sheet": echo(name), "sheets": names, "sheet_count": len(survey.sheets)},
        )
    if found.kind != "worksheet":
        raise LayoutRefusal(
            LAYOUT_SHEET_NOT_FOUND,
            f"Sheet {name!r} is a {found.kind}, not a worksheet of cells",
            {"sheet": name, "kind": found.kind},
        )
    if found.refusal is not None:
        raise found.refusal
    return found


def _decimal(cells: SheetCells, candidate: Candidate, rows: list[int]) -> str:
    commas = points = 0
    for row in rows:
        for column in range(candidate.left, candidate.right + 1):
            value = cells.value(row, column)
            if isinstance(value, str):
                comma, point = number_formats(value)
                commas += comma and not point
                points += point and not comma
    return "," if commas > points else "."


def _read(
    cells: SheetCells, name: str, candidate: Candidate, facts: SheetFacts, date1904: bool
) -> Sheet:
    rows = cells.data_rows(candidate.data_start, candidate.left, candidate.right)[0]
    decimal = _decimal(cells, candidate, rows)
    width = candidate.right - candidate.left + 1
    body: list[tuple[int, list[str]]] = []
    typed: list[list[int]] = [[] for _ in range(width)]
    spans = [0] * width
    for row in rows:
        texts = []
        for position in range(width):
            value = cells.value(row, candidate.left + position)
            texts.append(shown(value, decimal))
            if isinstance(value, int | float) and not isinstance(value, bool):
                typed[position].append(row)
            if isinstance(value, timedelta) and value >= _NO_SPAN and spans[position] >= 0:
                spans[position] += 1
            elif texts[-1]:
                spans[position] = -1
        body.append((row, texts))
    hms = ElapsedHms(kind="elapsed_hms")
    times: dict[int, TimeEncoding] = {p: hms for p, count in enumerate(spans) if count > 0}
    stored = {position: frozenset(found) for position, found in enumerate(typed) if found}
    for p, header_name in enumerate(candidate.header):
        if not re.fullmatch(r"(?:excel[ _])?(?:date|timestamp|serial date)", header_name, re.I):
            continue
        if p in stored and all(
            not text[p]
            or (
                i in stored[p]
                and (35064 if date1904 else 36526) <= float(text[p].replace(",", ".")) < 100_000
            )
            for i, text in body
        ):
            times[p] = Timestamp(
                kind="timestamp", format="excel_1904" if date1904 else "excel_1900"
            )
    try:
        container = WorkbookContainer(
            kind="workbook", sheet=name, header_rows=candidate.header_rows
        )
    except ValidationError as exc:
        reason = exc.errors(include_input=False)[0]["msg"]
        raise invalid("sheet_name", f"Sheet {echo(name)!r}: {reason}", sheet=echo(name)) from exc
    names = candidate.header_row + candidate.header_rows - 1
    header, units = candidate.header, candidate.unit_cells
    start = rows[-1] + 1 if rows else candidate.data_start
    past = {row: filled for row in range(start, cells.height) if (filled := cells.filled(row))}

    def texts(row: int) -> list[str]:
        return [shown(cells.value(row, candidate.left + p), decimal) for p in range(width)]

    trailing = tuple((row, texts(row)) for row in past)
    leading = tuple((row, texts(row)) for row in range(candidate.header_row) if cells.filled(row))
    stray = frozenset(
        row
        for row, filled in past.items()
        if any(not candidate.left <= column <= candidate.right for column in filled)
    ).union(row for row, _ in [*facts.errors, *facts.uncached] if row >= start)

    def label(row: int, position: int) -> str:
        error = facts.errors.get((row, candidate.left + position))
        if error is not None:
            return error.strip()
        value = cells.value(row, candidate.left + position)
        return (value if isinstance(value, str) else raw_text(value)).strip()

    return Sheet(
        container,
        names,
        header,
        units,
        tuple(body),
        stored,
        times,
        candidate.groups,
        trailing,
        stray,
        label,
        leading,
    )


def _drafted(
    data: bytes, chosen: SheetSurvey, header_row: int | None
) -> tuple[Candidate, Sheet, list[str]]:
    parts, grid = read_grid(data, chosen.name)
    cells = SheetCells(grid)
    if header_row is not None:
        if not 1 <= header_row <= cells.height or not cells.filled(header_row - 1):
            where = f"sheet {chosen.name!r}"
            raise header_row_refusal(header_row, cells.height, where, sheet=chosen.name)
        listed = (c for c in chosen.candidates if c.header_row == header_row - 1 and not c.across)
        candidate = next(listed, None) or cells.chosen(header_row - 1)
    elif chosen.primary is None:
        raise _not_tabular(
            f"Sheet {chosen.name!r} holds no header above rows of readings", sheet=chosen.name
        )
    else:
        candidate = chosen.primary
        for other in chosen.candidates:
            if (
                other.header_rows == 1
                and _same_readings(candidate, other)
                and all(other.header)
                and any(names_clock(h) for h in other.header)
            ):
                candidate = other
                break
    if candidate.unnamed:
        container = WorkbookContainer(kind="workbook", sheet=chosen.name, header_rows=1)
        body = tuple(
            (row, [shown(value) for value in values])
            for row, values in enumerate(grid.rows)
            if cells.filled(row)
        )
        typed = {
            p: frozenset(
                i for i, values in enumerate(grid.rows) if isinstance(values[p], int | float)
            )
            for p in range(cells.width)
        }
        return candidate, Sheet(container, -1, candidate.header, None, body, typed=typed), []
    if candidate.across:
        source = grid_matrix(grid, candidate.header_row)
        assert source is not None
        container = WorkbookContainer(kind="workbook", sheet=chosen.name, header_rows=1)
        table = across_sheet(container, source)
        if source.top > 0:
            labels = tuple(shown(value) for value in grid.rows[source.top - 1])
            if len(labels) > source.left and labels[source.left] and any(labels[source.left + 1 :]):
                table = replace(table, leading=((source.top - 1, list(labels)),))
        return candidate, table, []
    repeats = ()
    if candidate.header_rows == 1:

        def stored(row: int, column: int) -> str:
            value = cells.value(row, column)
            return (value if isinstance(value, str) else raw_text(value)).strip()

        def trimmed(row: int) -> tuple[str, ...]:
            return tuple(stored(row, c) for c in range(candidate.left, candidate.right + 1))

        matches = [
            row
            for row in range(cells.height)
            if stored(row, candidate.left) == candidate.header[0]
            and trimmed(row) == candidate.header
        ]
        repeats = sections(matches, cells.height, trimmed, candidate.units)
        if repeats:
            candidate = cells.chosen(repeats[0].header)
    table = _read(cells, chosen.name, candidate, parts.facts, parts.date1904)
    if not repeats and any(
        other.header_row > candidate.last_row + 1
        and (not cells.filled(other.header_row - 1) or other.title is not None)
        for other in chosen.candidates
    ):
        table = replace(table, end_row=candidate.last_row + 1, trailing=(), stray=frozenset())
    if repeats:
        body = tuple((row, values) for row, values in table.rows if row < repeats[0].end)
        table = replace(table, rows=body, sections=repeats, trailing=())
    return candidate, table, list(table.groups or ())


def _group_units(groups: list[str], candidate: Candidate, proposal: Proposal) -> Proposal:
    if not groups or proposal.fields.get("units") != "none":
        return proposal
    line = candidate.header_row + 2
    shown_units = tuple(
        Cell(line, position, candidate.header[position])
        for position, group in enumerate(groups)
        if trailing_unit(group) is not None
    )
    if not shown_units:
        return proposal
    fields = {**proposal.fields, "units": "in_header"}
    return replace(proposal, fields=fields, evidence={**proposal.evidence, "units": shown_units})


def _label(sheet: str, candidate: Candidate) -> str:
    top = candidate.header_row + 1
    rows = f"row {top}" if candidate.header_rows == 1 else f"rows {top}–{top + 1}"
    span = (
        f"{column_letters(candidate.left)}{top}:"
        f"{column_letters(candidate.right)}{candidate.last_row + 1}"
    )
    return f"{sheet} {span}, header in {rows}"


def _option(number: int, sheet: str, candidate: Candidate, *, drafted: bool) -> Option:
    sets: dict[str, object] = {}
    if drafted:
        sets = {
            "container.kind": "workbook",
            "container.sheet": sheet,
            "container.header_rows": candidate.header_rows,
            "header.find": list(candidate.header),
        }
    table = Table(sheet, candidate.header_row + 1)
    return Option(f"t{number}", _label(sheet, candidate), sets, table=table)


def _same_readings(a: Candidate, b: Candidate) -> bool:
    if (
        a.data_start != b.data_start
        or a.header_rows == b.header_rows
        or a.left != b.left
        or a.right != b.right
    ):
        return False
    two, one = (a, b) if a.header_rows == 2 else (b, a)
    if not two.timed or not one.timed or two.groups is None:
        return False
    if len(set(one.header)) != len(one.header):
        return False
    groups = {
        group
        for group, name in zip(two.groups, one.header, strict=True)
        if name and group and not names_clock(name) and not names_clock(group)
    }
    if len(groups) > 1:
        return False
    if len({label for group in two.groups if (label := vessel_label(group)) is not None}) > 1:
        return False
    return all(
        not group
        or (trailing_unit(group) is None and not names_clock(group))
        or (names_clock(group) and name.startswith(("[", "(")))
        for group, name in zip(two.groups, one.header, strict=True)
    )


def _others(
    survey: Survey, sheet: SheetSurvey, drafted: Candidate, chosen: bool
) -> list[tuple[str, Candidate]]:
    others = [
        (sheet.name, candidate)
        for candidate in sheet.candidates
        if candidate != drafted and candidate.timed and not _same_readings(drafted, candidate)
    ]
    if chosen:
        return others
    seen = {sheet.signature}
    for other in survey.likely():
        primary = other.primary
        if primary is None or not primary.timed or other.signature in seen:
            continue
        seen.add(other.signature)
        others.append((other.name, primary))
    return others


def _asked(proposal: Proposal, options: list[Option]) -> Proposal:
    evidence = tuple(proposal.evidence.get("header.find", ())[:EVIDENCE_CELLS])
    questions = (Question("", "table", (), tuple(options), evidence), *proposal.questions)
    numbered = tuple(replace(q, id=f"q{n}") for n, q in enumerate(questions, start=1))
    return replace(proposal, questions=numbered)


def propose_workbook(
    data: bytes, survey: Survey, sheet: str | None = None, header_row: int | None = None
) -> WorkbookDraft:
    """Return a draft profile for one table of a surveyed workbook.

    With no ``sheet``, the table is the first likely sheet's table with times; with no
    ``header_row``, the sheet's table with the most rows of readings. When another
    table could be meant, a ``table`` question asks first: another table of the sheet,
    a header of one row or two, or a likely sheet of another layout. A sheet the
    person named asks only about its own tables, a header row they named nothing.

    Raises:
        LayoutRefusal: ``layout_sheet_not_found`` when ``sheet`` names no worksheet;
            ``layout_header_row_out_of_range`` when the one-based ``header_row`` is blank
            or past the sheet's rows; ``layout_not_tabular`` when no table is found;
            the refusal that kept the sheet from being read.
    """
    chosen = _sheet(survey, sheet, header_row)
    candidate, table, groups = _drafted(data, chosen, header_row)
    proposal = _group_units(groups, candidate, propose_sheet(table))
    if header_row is None:
        others = _others(survey, chosen, candidate, sheet is not None)
        if table.sections:
            covered = {part.header for part in table.sections}
            others = [
                (name, other)
                for name, other in others
                if name != chosen.name or other.header_row not in covered
            ]
        if others:
            options = [_option(1, chosen.name, candidate, drafted=True)]
            for number, (name, other) in enumerate(others, start=2):
                options.append(_option(number, name, other, drafted=False))
            proposal = _asked(proposal, options)
    return WorkbookDraft(chosen.name, candidate, table, proposal)
