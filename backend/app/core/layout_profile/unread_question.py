"""Rows a draft would refuse for a reading with no time, and the label that leaves them unread."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from typing import Any

from app.core.layout_profile.cells import is_missing
from app.core.layout_profile.grammar import UNREAD_TEXT_CHARS, UNREAD_TEXTS
from app.core.layout_profile.proposal import Cell, Option, Proposal, Question
from app.core.layout_profile.sniff import looks_valued

EVIDENCE_ROWS = 5
_NO_MARKERS: frozenset[str] = frozenset()

Rows = Sequence[tuple[int, list[str]]]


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


def _labels(column: int, untimed: Rows, timed: Rows) -> list[str] | None:
    texts = [cells[column].strip() for _, cells in untimed]
    if any(_blank(text) or looks_valued(text) or len(text) > UNREAD_TEXT_CHARS for text in texts):
        return None
    labels = list(dict.fromkeys(texts))
    held = {cells[column].strip() for _, cells in timed}
    if len(labels) > UNREAD_TEXTS or held.intersection(labels):
        return None
    return labels


def unread_question(
    rows: Rows,
    drafted: Proposal,
    clocks: Collection[int],
    trailing: Rows = (),
) -> Question | None:
    """Return the question rows holding a reading and no time raise, or None when none do.

    A row is untimed when a value column holds a reading while its time column is blank, so
    the draft refuses the file with ``time_missing`` unless another answer keeps the row
    from being read. The columns are first those no question leaves open. Only when they
    raise no question are they also those that every answer to an open ``time_column``
    question reads as a value, and the row is untimed when each time column those answers
    give it is blank. The label column is the first whose cell in every untimed row is a
    text that reads as no number or time, none of which a row with a time in a ``clocks``
    column holds, nor a ``trailing`` row past the table that the executor still reads and
    that holds a cell outside that column and the unread columns. Its ``unread`` option
    lists those texts in ``unread_rows``; ``read`` keeps the rows and has no profile. With
    no untimed row, or no label column, no question is asked.
    """
    for answered in ((), ("time_column",)):
        question = _question(rows, _roles(drafted, answered), clocks, trailing)
        if question is not None:
            return question
    return None


def _question(
    rows: Rows,
    roles: Mapping[int, list[Mapping[str, Any]]],
    clocks: Collection[int],
    trailing: Rows,
) -> Question | None:
    times = {
        p: {role["time_column"] for role in given}
        for p, given in roles.items()
        if all(role["role"] == "value" for role in given)
    }
    untimed = [
        (index, cells)
        for index, cells in rows
        if any(
            not _blank(cells[v]) and all(_blank(cells[t]) for t in ts) for v, ts in times.items()
        )
    ]
    if not untimed:
        return None
    timed = [(index, cells) for index, cells in rows if any(not _blank(cells[c]) for c in clocks)]
    unread = {p for p, given in roles.items() if all(role["role"] == "unread" for role in given)}
    for column in range(len(untimed[0][1])):
        late = [(i, cells) for i, cells in trailing if _holds_more(cells, unread | {column})]
        labels = _labels(column, untimed, [*timed, *late])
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
