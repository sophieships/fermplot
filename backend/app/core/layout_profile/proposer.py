"""Drafting a grammar 1 layout profile from a delimited export, with questions for the rest."""

from __future__ import annotations

from itertools import islice
from typing import Any

from app.core.layout_profile.cells import is_missing, trailing_unit
from app.core.layout_profile.clock_questions import (
    clocks_for,
    identifier_question,
    process_time,
    resolve_temps,
)
from app.core.layout_profile.column_names import (
    COMMENT_NAME,
    SAMPLE_NAME,
    TAG_NAME,
    UNIT_NAME,
    VALUE_NAME,
    VESSEL_NAME,
    check_raw,
    metadata,
    possible_key,
)
from app.core.layout_profile.columns import Timestamp
from app.core.layout_profile.draft_rows import Filled
from app.core.layout_profile.headerless import unnamed_proposal
from app.core.layout_profile.label_review import Labels
from app.core.layout_profile.numbers import decimal_evidence, looks_measured
from app.core.layout_profile.proposal import (
    Cell,
    Option,
    Proposal,
    Question,
    QuestionKind,
    Table,
    across_question,
    numbered,
)
from app.core.layout_profile.quality_proposal import QualityReview
from app.core.layout_profile.sections import section_question
from app.core.layout_profile.series import series_question
from app.core.layout_profile.sniff import Sheet, read_sheet
from app.core.layout_profile.time_typing import (
    EVIDENCE_CELLS,
    UNREAD_OTHER,
    Cells,
    TimeTyping,
    is_number,
    paired_clocks,
    paired_values,
    time_questions,
    time_role,
    type_time,
)
from app.core.layout_profile.unread_question import unread_question
from app.core.layout_profile.value_formats import draft_units, unread_values
from app.core.layout_profile.vessels import vessel_choices

_NO_MARKERS: frozenset[str] = frozenset()
_FRAMES = (
    ("elapsed", "Each elapsed time column, for the columns after it", False),
    ("timestamp", "Each timestamp column, for the columns after it", True),
)
_TAG = {"role": "tag"}
_UNREAD_TEXT = {"role": "unread", "reason": "text"}
_UNREAD_COMMENT = {"role": "unread", "reason": "comment"}


def _value(time_column: int) -> dict[str, Any]:
    return {"role": "value", "time_column": time_column}


class _Draft:
    def __init__(self, sheet: Sheet) -> None:
        self.sheet = sheet
        self.find = sheet.header
        container = sheet.container.model_dump(mode="json")
        self.fields: dict[str, Any] = {
            "grammar_version": 1,
            **{f"container.{key}": value for key, value in container.items()},
            "header.find": list(self.find),
            "number.missing": ["-9999", "−9999"] if sheet.labview else [],
            "series": None,
            "target": "timeseries",
        }
        line = sheet.header_index + 1
        self.evidence: dict[str, tuple[Cell, ...]] = {
            "header.find": tuple(Cell(line, p, text) for p, text in enumerate(self.find))
        }
        self.questions: list[Question] = []
        self.filled: list[Cells] = (
            [Filled(sheet.packed.indices, col) for col in sheet.packed.columns]
            if sheet.packed
            else [
                [
                    (i, text.strip())
                    for i, text in sheet.cells(p)
                    if not is_missing(text, _NO_MARKERS)
                ]
                for p in range(len(self.find))
            ]
        )
        self.quality = QualityReview(sheet, self.filled)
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
        if len(cells) < 2:
            return False
        it = iter(cells)
        first = next(it)[1]
        return all(text == first for _, text in it)

    def _whole(self, position: int) -> bool:
        return all(text.lstrip("+-").isdigit() for _, text in self.filled[position])

    def _first(self, position: int) -> tuple[Cell, ...]:
        cells = islice(self.filled[position], EVIDENCE_CELLS)
        return tuple(Cell(index + 1, position, text) for index, text in cells)

    def _decimal(self) -> str:
        comma_count, point_count, ambiguous, commas, points = decimal_evidence(
            self.filled, self.sheet.typed, EVIDENCE_CELLS
        )
        decimal = "," if comma_count > point_count else "."
        self.shown = tuple(commas + points)
        self.ambiguous = ambiguous
        self.mixed = bool(comma_count and point_count)
        if self.mixed:
            return decimal
        if self.shown and not (comma_count or point_count):
            decimal = "," if commas else "."
            other = "." if commas else ","
            options = [
                Option(decimal, f"Decimal {decimal!r}", {"number.decimal": decimal}),
                Option(
                    "grouping", "Digit grouping", {"number.decimal": other, "number.grouping": True}
                ),
            ]
            self._ask("decimal", (), options, self.shown)
        else:
            mark = "," if decimal == "." else "."
            if mark in ambiguous:
                self._ask(
                    "decimal",
                    (),
                    [
                        Option(
                            "omit",
                            f"Leave out ambiguous {mark!r} values",
                            {"number.grouping": False},
                        ),
                        Option(
                            "grouping", f"Use {mark!r} for thousands", {"number.grouping": True}
                        ),
                    ],
                    (ambiguous[mark],),
                )
            self.fields["number.decimal"] = decimal
            self.evidence["number.decimal"] = self.shown
        return decimal

    def _mixed_decimal(self, numbers: list[int], texts: list[int], clocks: list[int]) -> None:
        other = "," if self.decimal == "." else "."
        sets: dict[str, Any] = {"number.decimal": other}
        for p in texts:
            fitting = clocks_for(p, clocks)
            if len(fitting) == 1 and all(is_number(t, other) for _, t in self.filled[p]):
                sets[f"columns.{p}"] = _value(fitting[0])
        for p in numbers:
            if not all(is_number(t, other) for _, t in self.filled[p]):
                sets[f"columns.{p}"] = _UNREAD_TEXT
        drafted = Option(
            self.decimal, f"Decimal {self.decimal!r}", {"number.decimal": self.decimal}
        )
        options = [drafted, Option(other, f"Decimal {other!r}", sets)]
        for mark in self.ambiguous:
            separator = "." if mark == "," else ","
            options.append(
                Option(
                    f"group_{mark}",
                    f"Decimal {separator!r}, thousands {mark!r}",
                    {"number.decimal": separator, "number.grouping": True},
                )
            )
        self._ask("decimal", (), options, tuple(self.ambiguous.values()) + self.shown)

    def _clock_option(
        self, option_id: str, label: str, chosen: list[int], values: list[int], clocks: list[int]
    ) -> Option | None:
        sets = {f"columns.{other}": UNREAD_OTHER for other in clocks if other not in chosen}
        for v in values:
            fitting = clocks_for(v, chosen)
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
            fitting = clocks_for(v, clocks)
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
            none = Option("none", "No recognized time column. Label elapsed hours as Time (h).", {})
            self._ask("time_column", (), [none], evidence)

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
                fitting = clocks_for(v, clocks)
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

    def proposal(self) -> Proposal:
        """Return the draft: every field the cells settle and a question for each they do not."""
        units = self.sheet.units
        typings: dict[int, TimeTyping] = {}
        constants: list[int] = []
        numbers: list[int] = []
        texts: list[int] = []
        empty: list[int] = []
        pairs = paired_clocks(self.sheet)

        extra = unread_values(self.find, self.filled)
        for p, header in enumerate(self.find):
            if p in pairs.values():
                self._set(p, UNREAD_OTHER)
                continue
            if p in pairs:
                self.filled[p] = paired_values(self.sheet, p, pairs[p])
            cells = self.filled[p]
            if self.sheet.labview and COMMENT_NAME.search(header):
                self._set(p, {"role": "unread", "reason": "labview_comment"})
                continue
            if p in extra and p not in self.quality.columns:
                self._set(p, extra[p])
                continue
            stored = self.sheet.times.get(p)
            typing = (
                TimeTyping(stored, evidence=self._first(p))
                if stored is not None
                else type_time(
                    p,
                    ("Time (s)" if self.sheet.labview else "Time")
                    if self.sheet.time_axis == p
                    else header,
                    cells,
                    self.decimal,
                    None if units is None else units[p],
                    pairs.get(p),
                )
            )
            if p in self.quality.columns or (self.sheet.records and p == self.sheet.records.column):
                self._set(p, _UNREAD_TEXT)
            elif VESSEL_NAME.fullmatch(header.split(" / ")[-1]):
                self._set(p, {"role": "identifier"} if self._constant(p) else _UNREAD_TEXT)
            elif (
                SAMPLE_NAME.fullmatch(header)
                or metadata(header)
                or (
                    header.casefold() == "unit"
                    and not self._constant(p)
                    and cells
                    and possible_key(header, cells)
                )
            ):
                self._set(p, _UNREAD_TEXT)
            elif not header:
                self._set(p, UNREAD_OTHER)
            elif typing is not None:
                typings[p] = typing
            elif (
                self.quality.columns
                and any(t.casefold() == "bad input" for _, t in cells)
                and all(is_number(t, self.decimal) or t.casefold() == "bad input" for _, t in cells)
            ):
                numbers.append(p)
            elif self._constant(p) and is_number(next(iter(cells))[1], self.decimal):
                constants.append(p)
            elif not cells:
                empty.append(p)
            elif sum(looks_measured(text, self.decimal) for _, text in cells) * 2 > len(cells):
                numbers.append(p)
            else:
                texts.append(p)
        process_time(self.sheet, self.filled, self.decimal, typings, self.questions)
        resolve_temps(typings, numbers, self.sheet, self.decimal)
        still = [p for p in typings if self._constant(p)]
        if len(still) < len(typings):
            constants = sorted([*constants, *still])
            typings = {p: typing for p, typing in typings.items() if p not in still}
        for p, typing in typings.items():
            if typing.time is not None:
                self._set(p, time_role(typing.time))
                self.evidence[f"columns.{p}"] = typing.evidence
        self.questions.extend(time_questions(typings))
        clocks = {p: typing.clock for p, typing in typings.items() if typing.clock is not None}
        stamped = {p for p, clock in clocks.items() if isinstance(clock, Timestamp)}
        check_raw(self.find, self.filled)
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
        for p in [*texts, *(p for p in empty if COMMENT_NAME.search(self.find[p]))]:
            if p not in keyed:
                comment = COMMENT_NAME.search(self.find[p])
                self._set(p, _UNREAD_COMMENT if comment else _UNREAD_TEXT)
        self._assign(values, sorted(clocks), stamped, long)
        if constants:
            self.questions.append(
                identifier_question(
                    constants,
                    sorted(clocks),
                    long,
                    self.filled,
                    self.decimal,
                    self.find,
                )
            )
        if self.mixed:
            self._mixed_decimal(numbers, texts, sorted(clocks))
        asked.update(
            int(k[8:])
            for q in self.questions
            if q.kind == "decimal"
            for o in q.options
            for k in o.sets
            if k.startswith("columns.")
        )
        complete = len(self.sheet.packed.indices) if self.sheet.packed else len(self.sheet.rows)
        labels = Labels(
            self.sheet, self.fields, self.filled, asked | set(self.quality.columns), tag, clocks
        )
        candidates = labels.columns + [
            p
            for p in numbers
            if p not in keyed
            and p not in asked
            and self._whole(p)
            and len(self.filled[p]) == complete
            and possible_key(self.find[p], self.filled[p])
        ]
        question = (
            section_question(self.sheet.sections, units is not None)
            if self.sheet.sections
            else series_question(self.sheet, clocks, self.decimal, tag, candidates, labels)
        )
        if question is not None:
            self.questions.append(question)
        drafted = Proposal(self.fields, tuple(self.questions), self.evidence)
        unread = labels.question or unread_question(self.sheet, drafted, clocks, self.decimal)
        if unread is not None:
            self.questions.append(unread)
        draft_units(self.sheet, self.find, long, self.fields, self.evidence)
        return Proposal(dict(self.fields), numbered(self.questions), dict(self.evidence))


def propose(data: bytes, header_row: int | None = None) -> Proposal:
    """Draft the delimited table at the chosen one-based header row or the detected header."""
    return propose_sheet(read_sheet(data, header_row))


def propose_sheet(sheet: Sheet) -> Proposal:
    """Return the draft ``propose`` gives for a table already read from a file's bytes."""
    builder = _Draft(sheet)
    if sheet.header_index < 0:
        return unnamed_proposal(builder.fields, builder.questions, builder.filled, builder.decimal)
    if sheet.end_row is not None:
        builder.fields["header.end_row"] = sheet.end_row
    if sheet.tables:
        choices = [
            Option(
                f"rows{first}",
                f"Rows {first + 1}–{end}",
                {"header.end_row": end} if first == sheet.header_index else {},
                table=Table(None, first + 1),
            )
            for first, end in sheet.tables
        ]
        builder._ask("shape", (), choices, ())
    draft = builder.proposal()
    if sheet.across is not None:
        return across_question(
            draft, sheet.across, sheet.leading, getattr(sheet.container, "sheet", None)
        )
    return builder.quality.apply(vessel_choices(draft, sheet))
