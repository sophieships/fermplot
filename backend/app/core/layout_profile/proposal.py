"""A drafted layout profile, the typed questions it leaves open, and the profile answers give."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any, Literal, get_args

from app.core.digests import UTF8_COMPACT, canonical_bytes
from app.core.layout_profile.grammar import LayoutProfile, parse_profile
from app.core.layout_profile.refusal import (
    LAYOUT_ANSWER_INVALID,
    LAYOUT_ANSWER_UNREADABLE,
    LayoutRefusal,
    echo,
)

QuestionKind = Literal[
    "table",
    "decimal",
    "time_encoding",
    "date_order",
    "elapsed_unit",
    "time_column",
    "identifier",
    "series",
    "shape",
    "sample_result",
    "unread_rows",
]
Answer = str | Mapping[int, str]
_NESTED = ("container", "header", "number", "quality", "row_choices")


@dataclass(frozen=True)
class Cell:
    """A cell shown as evidence: its one-based line, zero-based column and text."""

    row: int
    column: int
    text: str


@dataclass(frozen=True)
class Table:
    """A table of a file to draft from: a sheet, when it has sheets, and its header row.

    Attributes:
        sheet: The worksheet's name, or None for a delimited file.
        header_row: The one-based row the header starts at.
    """

    sheet: str | None
    header_row: int


@dataclass(frozen=True)
class Option:
    """One answer to a question and the profile fields it sets.

    Attributes:
        id: The answer's identifier within its question.
        label: The answer as a person reads it.
        sets: Profile field paths and the values the answer gives them. Empty when
            grammar 1 has no profile that reads the file this way, or when the option
            is another table, drafted only by proposing from it.
        explains: How many of the question's cases the answer accounts for: clock
            breaks for a series option, cells for a time encoding option.
        table: The table a ``table`` option reads.
    """

    id: str
    label: str
    sets: Mapping[str, Any]
    explains: int | None = None
    table: Table | None = None


@dataclass(frozen=True)
class Question:
    """A fact the bytes leave open, the answers that settle it and the cells that show why.

    Attributes:
        id: The question's identifier within its proposal.
        kind: What the question asks.
        columns: The header positions it concerns.
        options: The answers it takes.
        evidence: The cells behind it.
        per_column: Whether each column takes its own answer.
    """

    id: str
    kind: QuestionKind
    columns: tuple[int, ...]
    options: tuple[Option, ...]
    evidence: tuple[Cell, ...]
    per_column: bool = False

    def option(self, option_id: str) -> Option:
        """Return the option with ``option_id``.

        Raises:
            LayoutRefusal: ``layout_answer_invalid`` when the question has no such option.
        """
        for option in self.options:
            if option.id == option_id:
                return option
        raise _invalid(
            f"Question {self.id} has no option {echo(option_id)!r}",
            question=self.id,
            option=echo(option_id),
        )


@dataclass(frozen=True)
class Proposal:
    """A grammar 1 profile drafted from a file's bytes, with what it could not settle.

    Attributes:
        fields: The settled profile fields, by the paths ``profile_fields`` uses. An
            answer's ``sets`` replace them.
        questions: The questions whose answers complete the profile.
        evidence: The cells behind settled fields, by path.
        defaults: Editable decisions already in fields. The first option is selected.
    """

    fields: Mapping[str, Any]
    questions: tuple[Question, ...]
    evidence: Mapping[str, tuple[Cell, ...]]
    defaults: tuple[Question, ...] = ()


def _invalid(message: str, **context: object) -> LayoutRefusal:
    return LayoutRefusal(LAYOUT_ANSWER_INVALID, message, dict(context))


def profile_fields(profile: LayoutProfile) -> dict[str, Any]:
    """Return a profile's JSON fields by path: ``container.encoding``, ``columns.3``, ``series``."""
    fields: dict[str, Any] = {}
    for name, value in profile.model_dump(mode="json").items():
        if name == "columns":
            fields.update({f"columns.{index}": column for index, column in enumerate(value)})
        elif name in _NESTED:
            fields.update({f"{name}.{key}": item for key, item in value.items()})
        else:
            fields[name] = value
    return fields


def _applied(question: Question, given: Answer) -> Mapping[str, Any]:
    if not question.per_column:
        if not isinstance(given, str):
            raise _invalid(f"Question {question.id} takes one option", question=question.id)
        option = question.option(given)
        if not option.sets and option.table is not None:
            raise _invalid(
                f"Option {option.id} of question {question.id} is another table: draft "
                f"again from header row {option.table.header_row}",
                question=question.id,
                option=option.id,
                sheet=option.table.sheet,
                header_row=option.table.header_row,
            )
        if not option.sets:
            raise LayoutRefusal(
                LAYOUT_ANSWER_UNREADABLE,
                f"Cannot use {echo(option.label)!r}. Choose another option or edit the file.",
                {"question": question.id, "option": option.id},
            )
        return option.sets
    chosen = dict.fromkeys(question.columns, given) if isinstance(given, str) else dict(given)
    if set(chosen) != set(question.columns):
        raise _invalid(
            f"Question {question.id} takes one answer for each of columns {list(question.columns)}",
            question=question.id,
        )
    sets: dict[str, Any] = {}
    for column, option_id in chosen.items():
        option = question.option(option_id)
        path = f"columns.{column}"
        if path not in option.sets:
            raise LayoutRefusal(
                LAYOUT_ANSWER_UNREADABLE,
                f"Cannot read column {column + 1} as {echo(option.label)!r}. "
                "Choose another option or edit the file.",
                {"question": question.id, "option": option.id, "column_position": column},
            )
        sets[path] = option.sets[path]
    return sets


def _document(fields: Mapping[str, Any]) -> dict[str, Any]:
    document: dict[str, Any] = {}
    for path, value in fields.items():
        head, _, tail = path.partition(".")
        if head == "columns":
            continue
        if tail:
            document.setdefault(head, {})[tail] = value
        else:
            document[head] = value
    width = len(fields.get("header.find") or ())
    if fields.get("header.unnamed"):
        clock = next(p for p in range(width) if f"columns.{p}" in fields)
        document["columns"] = [
            fields.get(f"columns.{p}", {"role": "value", "time_column": clock})
            for p in range(width)
        ]
        return document
    unset = [position for position in range(width) if f"columns.{position}" not in fields]
    if unset:
        raise _invalid(f"Columns {unset} have no role", columns=unset)
    document["columns"] = [fields[f"columns.{position}"] for position in range(width)]
    return document


def answer(proposal: Proposal, answers: Mapping[str, Answer]) -> LayoutProfile:
    """Return the profile a proposal gives once each of its questions is answered.

    An answer is an option id, or for a ``per_column`` question a mapping from each of
    its columns to an option id.

    Raises:
        LayoutRefusal: ``layout_answer_invalid`` when a question is unanswered, an
            answer names no option, or names another table, which only a new proposal
            drafts; ``layout_answer_unreadable`` when the chosen option
            has no grammar 1 profile; ``layout_profile_invalid`` when the answered
            fields are not a grammar 1 profile.
    """
    known = {question.id for question in (*proposal.questions, *proposal.defaults)}
    unknown = sorted(set(answers) - known)
    if unknown:
        raise _invalid(f"No question has the id {echo(unknown[0])!r}", question=echo(unknown[0]))
    fields = dict(proposal.fields)
    clock = None
    for decision in proposal.defaults:
        if decision.id in answers:
            fields.update(_applied(decision, answers[decision.id]))
            if decision.kind == "time_column":
                clock = next(
                    c for c in decision.columns if fields[f"columns.{c}"]["role"] == "time"
                )
    for question in proposal.questions:
        if question.kind == "sample_result" and any(
            fields.get(f"columns.{cell.column}", {}).get("role") == "series_key"
            and fields.get("series") != {"select": cell.text}
            for cell in question.evidence
        ):
            continue
        if question.options[0].id == "unplaced" and fields.get("series") is None:
            continue
        if question.id not in answers:
            raise _invalid(f"Question {question.id} is not answered", question=question.id)
        for path, value in _applied(question, answers[question.id]).items():
            if path.startswith("columns.") and "series" in value:
                value = {**fields[path], **value}
            fields[path] = value
    if clock is not None:
        for path, role in fields.items():
            if path.startswith("columns.") and role["role"] == "value":
                fields[path] = {**role, "time_column": clock}
    return parse_profile(canonical_bytes(_document(fields), UTF8_COMPACT))


def across_question(
    draft: Proposal, top: int, leading: tuple[tuple[int, list[str]], ...], sheet: str | None
) -> Proposal:
    fields = {"header.across": top}
    option = Option("across", f"Time across row {top + 1}, measurements below", fields)
    evidence = ()
    if leading:
        row, labels = leading[0]
        example = " · ".join(t for t in labels[:5] if t)
        evidence = (Cell(row + 1, 0, f"Row {row + 1} left out of readings · {example}"),)
    down = Option("down", "Time down the first column", {}, table=Table(sheet, top + 1))
    question = Question("orientation", "shape", (), (option, down), evidence)
    return replace(draft, fields={**draft.fields, **fields}, questions=(question, *draft.questions))


def numbered(questions: list[Question]) -> tuple[Question, ...]:
    order = get_args(QuestionKind)
    ordered = sorted(questions, key=lambda question: order.index(question.kind))
    return tuple(replace(q, id=f"q{n}") for n, q in enumerate(ordered, start=1))
