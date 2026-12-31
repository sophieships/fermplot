"""Rows a draft would refuse for a reading with no time, and the label that leaves them unread."""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from itertools import chain
from typing import Any

from app.core.layout_profile.cells import CellRejected, is_missing, join_clock, read_time
from app.core.layout_profile.column_names import SAMPLE_NAME, SAMPLE_TYPE
from app.core.layout_profile.columns import TimeEncoding, Timestamp
from app.core.layout_profile.draft_rows import too_many_labels
from app.core.layout_profile.grammar import UNREAD_TEXT_CHARS, UNREAD_TEXTS
from app.core.layout_profile.proposal import Cell, Option, Proposal, Question
from app.core.layout_profile.sections import looks_valued
from app.core.layout_profile.sniff import Sheet
from app.core.layout_profile.time_typing import is_number

EVIDENCE_ROWS = 5
_NO_MARKERS: frozenset[str] = frozenset()

Rows = Sequence[tuple[int, list[str]]]
Timed = Iterable[tuple[int, list[str]]]
Times = Mapping[int, Collection[int]]
Clocks = Mapping[int, TimeEncoding]


def _blank(text: str) -> bool:
    return is_missing(text, _NO_MARKERS)


def _holds_more(cells: list[str], quiet: Collection[int]) -> bool:
    return any(not _blank(text) for position, text in enumerate(cells) if position not in quiet)


def _roles(drafted: Proposal, answered: Collection[str]) -> dict[int, list[Mapping[str, Any]]]:
    asked = {
        path
        for question in drafted.questions
        if question.kind not in answered
        for option in question.options
        for path in option.sets
    }
    given = [
        drafted.fields,
        *(
            o.sets
            for question in drafted.questions
            if question.kind in answered
            for o in question.options
        ),
    ]
    roles: dict[int, list[Mapping[str, Any]]] = {}
    for sets in given:
        for path, role in sets.items():
            head, _, position = path.partition(".")
            if head == "columns" and path not in asked:
                roles.setdefault(int(position), []).append(role)
    return roles


def _series_columns(drafted: Proposal) -> set[int]:
    fields = [
        drafted.fields,
        *(option.sets for q in drafted.questions if q.kind == "series" for option in q.options),
    ]
    return {
        int(path.removeprefix("columns."))
        for sets in fields
        for path, role in sets.items()
        if path.startswith("columns.") and role["role"] == "series_key"
    }


def _untimed(cells: list[str], times: Times, missing: frozenset[str]) -> bool:
    return any(
        not is_missing(cells[v], missing) and all(is_missing(cells[t], missing) for t in ts)
        for v, ts in times.items()
    )


def _clock_status(
    index: int, cells: list[str], clocks: Clocks, decimal: str, missing: frozenset[str]
) -> tuple[bool, bool]:
    timed = rejected = False
    for position, encoding in clocks.items():
        text = cells[position]
        if is_missing(text, missing):
            continue
        if isinstance(encoding, Timestamp) and encoding.clock_column is not None:
            text = join_clock(text, cells[encoding.clock_column])
        try:
            read_time(
                encoding, text, decimal=decimal, zone="UTC", row_number=index + 1, column_name=""
            )
        except CellRejected:
            rejected = True
        else:
            timed = True
    return timed, rejected


def _past(
    sheet: Sheet, times: Times, clocks: Clocks, decimal: str, missing: frozenset[str]
) -> tuple[Rows, Rows]:
    if sheet.stray:
        return [], []
    last_timed = 0
    rejected = []
    for n, (index, cells) in enumerate(sheet.trailing):
        timed, invalid = _clock_status(index, cells, clocks, decimal, missing)
        if timed:
            last_timed = n
        if invalid:
            rejected.append((index, cells))
    if not last_timed:
        return [], []
    past = [
        (index, cells)
        for index, cells in sheet.trailing[:last_timed]
        if _untimed(cells, times, missing)
        and all(is_missing(cells[c], missing) for c in clocks)
        and all(is_missing(cells[v], missing) or is_number(cells[v], decimal) for v in times)
    ]
    if sum(_untimed(cells, times, missing) for _, cells in sheet.trailing) > len(past):
        return [], []
    return past, rejected


def _blocked_by_clock(
    sheet: Sheet, offered: Rows, rejected: Rows, series_columns: Collection[int]
) -> bool:
    if not rejected:
        return False
    keys = {
        column: {sheet.matched(index, cells, column) for index, cells in offered}
        for column in series_columns
    }
    return any(
        all(sheet.matched(index, cells, column) in values for column, values in keys.items())
        for index, cells in rejected
    )


def _labels(sheet: Sheet, column: int, untimed: Rows, timed: Timed) -> list[str] | None:
    texts = [cells[column].strip() for _, cells in untimed]
    if any(_blank(text) or looks_valued(text) or len(text) > UNREAD_TEXT_CHARS for text in texts):
        return None
    if any(
        sheet.matched(index, cells, column) != text
        for (index, cells), text in zip(untimed, texts, strict=True)
    ):
        return None
    labels = list(dict.fromkeys(texts))
    if len(labels) > UNREAD_TEXTS or any(
        sheet.matched(i, cells, column) in labels for i, cells in timed
    ):
        return None
    return labels


def _question(
    sheet: Sheet, untimed: Rows, timed: Callable[[], Timed], others: Rows, unread: set[int]
) -> Question | None:
    for column in range(len(untimed[0][1])):
        late = [(i, cells) for i, cells in others if _holds_more(cells, unread | {column})]
        labels = _labels(sheet, column, untimed, chain(timed(), late))
        if labels is None:
            continue
        named = ", ".join(labels)
        sets = {"unread_rows": {"column": column, "texts": sorted(labels)}}
        options = (
            Option("unread", f"Leave out rows labelled {named}", sets),
            Option("read", f"Read rows labelled {named}", {}),
        )
        shown = untimed[:EVIDENCE_ROWS]
        evidence = tuple(Cell(index + 1, column, cells[column].strip()) for index, cells in shown)
        return Question("", "unread_rows", (column,), options, evidence)
    return None


def _asked(
    sheet: Sheet,
    roles: Mapping[int, list[Mapping[str, Any]]],
    clocks: Clocks,
    decimal: str,
    missing: frozenset[str],
    series_columns: Collection[int],
) -> Question | None:
    times = {
        p: {role["time_column"] for role in given}
        for p, given in roles.items()
        if all(role["role"] == "value" for role in given)
    }
    untimed = []
    seen: list[set[str]] = [set() for _ in sheet.header]
    for index, cells in sheet.all_rows():
        if not _untimed(cells, times, missing):
            continue
        keep = len(untimed) < EVIDENCE_ROWS or not sheet.packed
        if sheet.packed:
            # Once a column has more labels than the grammar allows, it cannot be offered.
            for values, text in zip(seen, cells, strict=True):
                if len(values) <= UNREAD_TEXTS and text.strip() not in values:
                    values.add(text.strip())
                    keep = True
        if keep:
            if len(untimed) * len(cells) > 500_000 and sheet.packed:
                raise too_many_labels()
            untimed.append((index, cells))

    def timed() -> Timed:
        return (
            (index, cells)
            for index, cells in sheet.all_rows()
            if any(not is_missing(cells[c], missing) for c in clocks)
        )

    unread = {p for p, given in roles.items() if all(role["role"] == "unread" for role in given)}
    past, rejected = _past(sheet, times, clocks, decimal, missing)
    if past:
        offered = [*untimed, *past]
        if not _blocked_by_clock(sheet, offered, rejected, series_columns):
            asked = {index for index, _ in past}
            others = [(index, cells) for index, cells in sheet.trailing if index not in asked]
            question = _question(
                sheet, offered, lambda: chain(timed(), sheet.leading), others, unread
            )
            if question is not None:
                return question
    return _question(sheet, untimed, timed, sheet.trailing, unread) if untimed else None


_REJECTED = re.compile(
    r"^(?:rejected|invalid|rejet[ée]e?|verworfen|ungültig|repeat(?:ed)? injection)\b", re.I
)


_CONTROL = re.compile(
    r"^(?:blank|standard|control|std|negative control|positive control)(?:[ _-]*\d+)?$", re.I
)


def _rejected(sheet: Sheet) -> Question | None:
    for p, header in enumerate(sheet.header):
        control = bool(SAMPLE_TYPE.fullmatch(header) or SAMPLE_NAME.fullmatch(header))
        if not control and header.casefold() not in {
            "status",
            "validation",
            "approval",
            "freigabe",
        }:
            continue
        match = _CONTROL if control else _REJECTED
        entries = [(i, t.strip()) for i, t in sheet.cells(p) if match.match(t.strip())]
        labels = sorted({t for _, t in entries})
        if (
            not labels
            or len(labels) > UNREAD_TEXTS
            or any(len(t) > UNREAD_TEXT_CHARS for t in labels)
        ):
            continue
        options = (
            Option(
                "controls" if control else "reject",
                f"Leave out {len(entries)} reference rows"
                if control
                else f"Leave out {len(entries)} rejected rows",
                {"unread_rows": {"column": p, "texts": labels}},
            ),
        )
        if control:
            options += (
                Option("keep", "These labels name experimental samples", {"unread_rows": None}),
            )
        evidence = tuple(Cell(i + 1, p, t) for i, t in entries[:EVIDENCE_ROWS])
        return Question("", "unread_rows", (p,), options, evidence)
    return None


def unread_question(
    sheet: Sheet,
    drafted: Proposal,
    clocks: Clocks,
    decimal: str,
) -> Question | None:
    """Return the question rows holding a reading and no time raise, or None when none do.

    A row of the table is untimed when a value column holds a reading while its time
    column is blank, so the draft refuses the file with ``time_missing`` unless another
    answer keeps the row from being read. The columns are first those no question leaves
    open. Only when they raise no question are they also those that every answer to an
    open ``time_column`` question reads as a value, and the row is untimed when each time
    column those answers give it is blank. Rows of ``sheet.trailing``, past the table, are
    untimed the same way only when each has no cell in a ``clocks`` column, each value cell
    it fills is a number under ``decimal``, and a later trailing row has a cell that
    reads as a time in its clock's encoding. An unreadable trailing clock withholds
    those rows unless, in a drafted series column, its row has a different key from
    every row the question would offer. No trailing row can be in ``sheet.stray`` and
    no other trailing row can be untimed. The label column is the first whose cell in
    every untimed row is a text that reads as no number or time and is the text the
    executor compares, none of which a row of the table with a cell in a ``clocks``
    column holds, nor another trailing row with a cell outside that column and the unread
    columns, nor, when trailing rows are labelled, a row of ``sheet.leading``. When no
    column labels the trailing rows with the table's, the table's are labelled alone.
    Its ``unread`` option lists those texts in ``unread_rows``; ``read`` keeps the rows
    and has no profile. With no untimed row, or no label column, no question is asked.
    """
    if records := sheet.records:
        names = ", ".join(records.texts)
        sets = {"unread_rows": records.model_dump(mode="json")}
        options = [
            Option(
                "unread",
                f"Read M measurements and leave out {len(sheet.omitted)} rows ({names})",
                sets,
            ),
            Option("read", "Read all record types", {}),
        ]
        evidence = tuple(
            Cell(i + 1, records.column, text) for i, text in sheet.omitted[:EVIDENCE_ROWS]
        )
        return Question("", "unread_rows", (records.column,), tuple(options), evidence)
    if not sheet.sections and (rejected := _rejected(sheet)):
        return rejected
    missing = frozenset(marker.casefold() for marker in drafted.fields.get("number.missing", ()))
    series_columns = _series_columns(drafted)
    for answered in ((), ("time_column",)):
        question = _asked(
            sheet, _roles(drafted, answered), clocks, decimal, missing, series_columns
        )
        if question is not None:
            return question
    return None
