"""Drafting a grammar 1 layout profile from a delimited export, with questions for the rest."""

from __future__ import annotations

import re
from typing import Any

from app.core.layout_profile.cells import is_missing, trailing_unit
from app.core.layout_profile.column_names import (
    COMMENT_NAME,
    ROLE_NAME,
    TAG_NAME,
    UNIT_NAME,
    VALUE_NAME,
    VESSEL_NAME,
    metadata,
    possible_key,
)
from app.core.layout_profile.columns import Timestamp
from app.core.layout_profile.headerless import unnamed_proposal
from app.core.layout_profile.proposal import (
    Cell,
    Option,
    Proposal,
    Question,
    QuestionKind,
    across_question,
    numbered,
)
from app.core.layout_profile.sections import section_question
from app.core.layout_profile.series import series_question
from app.core.layout_profile.sniff import Sheet, read_sheet
from app.core.layout_profile.time_typing import (
    EVIDENCE_CELLS,
    UNREAD_OTHER,
    TimeTyping,
    is_number,
    time_role,
    type_time,
)
from app.core.layout_profile.unread_question import unread_question
from app.core.layout_profile.vessels import vessel_choices

_NO_MARKERS: frozenset[str] = frozenset()
_COMMA_NUMBER = re.compile(r"[+-]?\d*,\d+(?:[eE][+-]?\d+)?", re.ASCII)
_POINT_NUMBER = re.compile(r"[+-]?\d*\.\d+(?:[eE][+-]?\d+)?", re.ASCII)
_GROUP_DIGITS = 3
_FRAMES = (
    ("elapsed", "Each elapsed time column, for the columns after it", False),
    ("timestamp", "Each timestamp column, for the columns after it", True),
)
_TIME_KINDS: tuple[QuestionKind, ...] = ("time_encoding", "date_order", "elapsed_unit")
_IDENTIFIER = {"role": "identifier"}
_TAG = {"role": "tag"}
_UNREAD_TEXT = {"role": "unread", "reason": "text"}
_UNREAD_COMMENT = {"role": "unread", "reason": "comment"}


def _value(time_column: int) -> dict[str, Any]:
    return {"role": "value", "time_column": time_column}


def _clocks_for(position: int, clocks: list[int]) -> list[int]:
    left = [clock for clock in clocks if clock < position]
    if not left:
        return clocks
    run = [left[-1]]
    while run[-1] - 1 in clocks:
        run.append(run[-1] - 1)
    return sorted(run)


class _Draft:
    """One file's draft profile: settled fields, the cells behind them and the open questions."""

    def __init__(self, sheet: Sheet) -> None:
        self.sheet = sheet
        self.find = sheet.header
        container = sheet.container.model_dump(mode="json")
        self.fields: dict[str, Any] = {
            "grammar_version": 1,
            **{f"container.{key}": value for key, value in container.items()},
            "header.find": list(self.find),
            "number.missing": [],
            "series": None,
            "target": "timeseries",
        }
        line = sheet.header_index + 1
        self.evidence: dict[str, tuple[Cell, ...]] = {
            "header.find": tuple(Cell(line, p, text) for p, text in enumerate(self.find))
        }
        self.questions: list[Question] = []
        self.filled = [
            [(i, text.strip()) for i, text in sheet.cells(p) if not is_missing(text, _NO_MARKERS)]
            for p in range(len(self.find))
        ]
        self.decimal = self._decimal()

    def _set(self, position: int, role: dict[str, Any]) -> None:
        self.fields[f"columns.{position}"] = role

    def _ask(
        self,
        kind: QuestionKind,
        columns: tuple[int, ...],
        options: list[Option],
        evidence: tuple[Cell, ...],
        *,
        per_column: bool = False,
    ) -> None:
        self.questions.append(Question("", kind, columns, tuple(options), evidence, per_column))

    def _constant(self, position: int) -> bool:
        cells = self.filled[position]
        return len(cells) > 1 and len({text for _, text in cells}) == 1

    def _whole(self, position: int) -> bool:
        return all(text.lstrip("+-").isdigit() for _, text in self.filled[position])

    def _first(self, position: int) -> tuple[Cell, ...]:
        cells = self.filled[position][:EVIDENCE_CELLS]
        return tuple(Cell(index + 1, position, text) for index, text in cells)

    def _decimal(self) -> str:
        comma_count = point_count = 0
        grouped = True
        commas: list[Cell] = []
        points: list[Cell] = []
        for position, cells in enumerate(self.filled):
            typed = self.sheet.typed.get(position, frozenset())
            for index, text in cells:
                if index in typed:
                    continue
                if _COMMA_NUMBER.fullmatch(text):
                    comma_count += 1
                    evidence, separator = commas, ","
                elif _POINT_NUMBER.fullmatch(text):
                    point_count += 1
                    evidence, separator = points, "."
                else:
                    continue
                if len(evidence) < EVIDENCE_CELLS:
                    evidence.append(Cell(index + 1, position, text))
                if grouped and len(text.rpartition(separator)[2]) != _GROUP_DIGITS:
                    grouped = False
        decimal = "," if comma_count > point_count else "."
        self.shown = tuple(commas + points)
        self.mixed = bool(commas and points)
        if self.mixed:
            return decimal
        if grouped and self.shown:
            options = [
                Option(decimal, f"Decimal {decimal!r}", {"number.decimal": decimal}),
                Option("grouping", "Digit grouping", {}),
            ]
            self._ask("decimal", (), options, self.shown)
        else:
            self.fields["number.decimal"] = decimal
            self.evidence["number.decimal"] = self.shown
        return decimal

    def _mixed_decimal(self, numbers: list[int], texts: list[int], clocks: list[int]) -> None:
        other = "," if self.decimal == "." else "."
        sets: dict[str, Any] = {"number.decimal": other}
        for p in texts:
            fitting = _clocks_for(p, clocks)
            if len(fitting) == 1 and all(is_number(t, other) for _, t in self.filled[p]):
                sets[f"columns.{p}"] = _value(fitting[0])
        for p in numbers:
            if not all(is_number(t, other) for _, t in self.filled[p]):
                sets[f"columns.{p}"] = _UNREAD_TEXT
        drafted = Option(
            self.decimal, f"Decimal {self.decimal!r}", {"number.decimal": self.decimal}
        )
        options = [drafted, Option(other, f"Decimal {other!r}", sets)]
        self._ask("decimal", (), options, self.shown)

    def _time_questions(self, typings: dict[int, TimeTyping]) -> None:
        for kind in _TIME_KINDS:
            group = {p: typing for p, typing in typings.items() if typing.ask == kind}
            if not group:
                continue
            choices = [(p, choice) for p, typing in group.items() for choice in typing.choices]
            options = []
            for option_id in dict.fromkeys(choice.id for _, choice in choices):
                same = [(p, choice) for p, choice in choices if choice.id == option_id]
                sets = {f"columns.{p}": c.column for p, c in same if c.column is not None}
                counts = [c.explains for _, c in same if c.explains is not None]
                explains = sum(counts) if counts else None
                options.append(Option(option_id, same[0][1].label, sets, explains))
            evidence = tuple(cell for typing in group.values() for cell in typing.evidence)
            self._ask(kind, tuple(group), options, evidence, per_column=True)

    def _clock_option(
        self, option_id: str, label: str, chosen: list[int], values: list[int], clocks: list[int]
    ) -> Option | None:
        sets = {f"columns.{other}": UNREAD_OTHER for other in clocks if other not in chosen}
        for v in values:
            fitting = _clocks_for(v, chosen)
            if len(fitting) != 1:
                return None
            sets[f"columns.{v}"] = _value(fitting[0])
        return Option(option_id, label, sets)

    def _assign(self, values: list[int], clocks: list[int], stamped: set[int], long: bool) -> None:
        mixed = 0 < len(stamped) < len(clocks)
        if mixed or (long and len(clocks) > 1):
            found = [self._clock_option(str(c), self.find[c], [c], values, clocks) for c in clocks]
            if not long:
                elapsed = [clock for clock in clocks if clock not in stamped]
                for option_id, label, frame in _FRAMES:
                    chosen = sorted(stamped) if frame else elapsed
                    if len(chosen) > 1:
                        found.append(self._clock_option(option_id, label, chosen, values, clocks))
            options = [option for option in found if option is not None]
            evidence = tuple(Cell(self.sheet.header_index + 1, p, self.find[p]) for p in clocks)
            self._ask("time_column", tuple(clocks), options, evidence)
            return
        unplaced = {}
        for v in values:
            fitting = _clocks_for(v, clocks)
            if len(fitting) == 1:
                self._set(v, _value(fitting[0]))
            elif fitting:
                unplaced[v] = fitting
        if unplaced:
            options = []
            for clock in dict.fromkeys(c for fitting in unplaced.values() for c in fitting):
                sets = {
                    f"columns.{v}": _value(clock) for v, fit in unplaced.items() if clock in fit
                }
                options.append(Option(str(clock), self.find[clock], sets))
            evidence = tuple(cell for v in unplaced for cell in self._first(v)[:1])
            self._ask("time_column", tuple(unplaced), options, evidence, per_column=True)
        elif not clocks:
            line = self.sheet.header_index + 1
            evidence = tuple(Cell(line, p, text) for p, text in enumerate(self.find))
            none = Option("none", "No column holds times grammar 1 reads", {})
            self._ask("time_column", (), [none], evidence)

    def _identifiers(self, constants: list[int], clocks: list[int], long: bool) -> None:
        numeric = [p for p in constants if is_number(self.filled[p][0][1], self.decimal)]
        named = {f"columns.{p}": _IDENTIFIER for p in constants}
        options = [Option("identifier", "Identifier", named)]
        placed = {}
        for p in [] if long else numeric:
            fitting = _clocks_for(p, clocks)
            if len(fitting) == 1:
                placed[f"columns.{p}"] = _value(fitting[0])
        unread = {f"columns.{p}": _UNREAD_TEXT for p in constants if p not in numeric}
        if long:
            unread.update({f"columns.{p}": UNREAD_OTHER for p in numeric})
        roles = (("value", placed), ("unread", unread))
        options += [Option(i, i.title(), sets) for i, sets in roles if sets]
        evidence = tuple(cell for p in constants for cell in self._first(p)[:1])
        self._ask("identifier", tuple(constants), options, evidence, per_column=True)

    def _shape(
        self, numbers: list[int], texts: list[int], empty: list[int], clocks: list[int]
    ) -> tuple[int | None, list[int]]:
        find = self.find
        named = [p for p in numbers if VALUE_NAME.fullmatch(find[p])]
        tags = [p for p in texts if TAG_NAME.search(find[p])]
        loose = [p for p in numbers if TAG_NAME.search(find[p]) and trailing_unit(find[p]) is None]
        unit = next((p for p in texts if UNIT_NAME.fullmatch(find[p])), None)
        if not tags and not loose and len(named) == 1:
            loose = [p for p in texts if p != unit]
        unit_in_header = any(trailing_unit(find[p]) for p in named)
        settled = len(tags) == 1 and not self._constant(tags[0]) and len(named) == 1
        if settled and named == numbers and not loose and not unit_in_header:
            self.fields["shape"] = "long"
            self.evidence["shape"] = self._first(tags[0])
            return tags[0], named
        self.fields["shape"] = "wide"
        values = [*numbers, *(p for p in empty if not COMMENT_NAME.search(find[p]))]
        tags += loose
        if tags:
            measured = named if len(named) == 1 else [p for p in numbers if p not in tags]
            options = [Option("wide", "Wide", {"shape": "wide"})]
            for t, v in ((t, v) for t in tags for v in measured if v != t):
                fitting = _clocks_for(v, clocks)
                if len(fitting) == 1:
                    sets: dict[str, Any] = {
                        f"columns.{o}": UNREAD_OTHER for o in values if o not in (t, v)
                    }
                    sets |= {f"columns.{t}": _TAG, f"columns.{v}": _value(fitting[0])}
                    sets |= {"shape": "long", "units": "none"}
                    if unit is not None:
                        sets[f"columns.{unit}"] = {"role": "unit"}
                    elif trailing_unit(find[v]) is not None:
                        sets = {}
                    options.append(Option(f"{t}:{v}", f"{find[t]} names {find[v]}", sets))
            evidence = tuple(cell for t in tags for cell in self._first(t))
            self._ask("shape", (*tags, *([] if unit is None else [unit])), options, evidence)
        return None, values

    def _units(self, long: bool) -> None:
        line = self.sheet.header_index + 1
        if long:
            self.fields["units"] = "none"
        elif self.sheet.units is not None:
            self.fields["units"] = "row_below_header"
            units = enumerate(self.sheet.units)
            self.evidence["units"] = tuple(Cell(line + 1, p, t) for p, t in units if t.strip())
        else:
            bracketed = [
                p for p, header in enumerate(self.find) if trailing_unit(header) is not None
            ]
            self.fields["units"] = "in_header" if bracketed else "none"
            self.evidence["units"] = tuple(Cell(line, p, self.find[p]) for p in bracketed)

    def proposal(self) -> Proposal:
        """Return the draft: every field the cells settle and a question for each they do not."""
        units = self.sheet.units
        typings: dict[int, TimeTyping] = {}
        constants: list[int] = []
        numbers: list[int] = []
        texts: list[int] = []
        empty: list[int] = []
        for p, header in enumerate(self.find):
            cells = self.filled[p]
            stored = self.sheet.times.get(p)
            if self.sheet.time_axis and header.casefold() == "x_value":
                header = "Time"
            typing = (
                TimeTyping(stored, evidence=self._first(p))
                if stored is not None
                else type_time(p, header, cells, self.decimal, None if units is None else units[p])
            )
            if self.sheet.records and p == self.sheet.records.column:
                self._set(p, _UNREAD_TEXT)
            elif metadata(header):
                self._set(p, _UNREAD_TEXT)
            elif not header:
                self._set(p, UNREAD_OTHER)
            elif typing is not None:
                typings[p] = typing
            elif self._constant(p) and (
                is_number(cells[0][1], self.decimal) or not ROLE_NAME.search(header)
            ):
                constants.append(p)
            elif not cells:
                empty.append(p)
            elif all(is_number(text, self.decimal) for _, text in cells):
                numbers.append(p)
            else:
                texts.append(p)
        still = [p for p in typings if self._constant(p)]
        if len(still) < len(typings):
            constants = sorted([*constants, *still])
            typings = {p: typing for p, typing in typings.items() if p not in still}
        for p, typing in typings.items():
            if typing.time is not None:
                self._set(p, time_role(typing.time))
                self.evidence[f"columns.{p}"] = typing.evidence
        self._time_questions(typings)
        clocks = {p: typing.clock for p, typing in typings.items() if typing.clock is not None}
        stamped = {p for p, clock in clocks.items() if isinstance(clock, Timestamp)}
        tag, values = self._shape(numbers, texts, empty, sorted(clocks))
        long = tag is not None
        keyed = set()
        if tag is not None:
            self._set(tag, _TAG)
            unit_columns = [p for p in texts + empty if UNIT_NAME.fullmatch(self.find[p])]
            for p in unit_columns[:1]:
                self._set(p, {"role": "unit"})
            keyed = {tag, *values, *unit_columns[:1]}
            for p in [*numbers, *empty]:
                if p not in keyed:
                    self._set(p, UNREAD_OTHER)
        asked = keyed | {p for question in self.questions for p in question.columns}
        unasked = [p for p in texts if self._constant(p) and p not in asked]
        constants = sorted([*constants, *unasked])
        texts = [p for p in texts if p not in unasked]
        for p in [*texts, *(p for p in empty if COMMENT_NAME.search(self.find[p]))]:
            if p not in keyed:
                comment = COMMENT_NAME.search(self.find[p])
                self._set(p, _UNREAD_COMMENT if comment else _UNREAD_TEXT)
        self._assign(values, sorted(clocks), stamped, long)
        if constants:
            self._identifiers(constants, sorted(clocks), long)
        if self.mixed:
            self._mixed_decimal(numbers, texts, sorted(clocks))
        complete = len(self.sheet.rows)
        candidates = [
            p
            for p in [*(p for p in numbers if self._whole(p)), *texts]
            if p not in keyed
            and (len(self.filled[p]) == complete or VESSEL_NAME.fullmatch(self.find[p]))
            and possible_key(self.find[p], self.filled[p])
            and p not in asked
        ]
        rows = dict(self.sheet.rows)
        labels = [p for p in candidates if p in texts]
        question = (
            section_question(self.sheet.sections, units is not None)
            if self.sheet.sections
            else series_question(rows, clocks, self.decimal, tag, candidates, self.find, labels)
        )
        if question is not None:
            self.questions.append(question)
        drafted = Proposal(self.fields, tuple(self.questions), self.evidence)
        if (unread := unread_question(self.sheet, drafted, clocks, self.decimal)) is not None:
            self.questions.append(unread)
        self._units(long)
        return Proposal(dict(self.fields), numbered(self.questions), dict(self.evidence))


def propose(data: bytes, header_row: int | None = None) -> Proposal:
    """Return a draft grammar 1 profile for a delimited export, with what it leaves open.

    The bytes settle the encoding, delimiter, and header and units rows; the cells settle
    the decimal separator, time columns and shape where only one reading fits them. Where
    more than one does, a question is asked, never guessed: date order, an elapsed
    column's unit, a column that never changes, the key a restarting clock needs, a
    column of mixed time encodings. No model, network or database is used.

    The one-based ``header_row``, when given, is the header in place of the row found.

    Raises:
        LayoutRefusal: ``layout_not_tabular`` when the bytes hold no table,
            ``layout_header_row_out_of_range`` for a blank or missing ``header_row``, or
            the executor's container refusal when they do not decode or tokenize.
    """
    return propose_sheet(read_sheet(data, header_row))


def propose_sheet(sheet: Sheet) -> Proposal:
    """Return the draft ``propose`` gives for a table already read from a file's bytes."""
    builder = _Draft(sheet)
    if sheet.header_index < 0:
        return unnamed_proposal(builder.fields, builder.questions, builder.filled, builder.decimal)
    draft = builder.proposal()
    if sheet.across is not None:
        return across_question(
            draft, sheet.across, sheet.leading, getattr(sheet.container, "sheet", None)
        )
    return vessel_choices(draft, sheet)
