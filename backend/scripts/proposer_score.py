"""Score deterministic and saved layout drafts offline, one case per file and vessel."""

from __future__ import annotations

import argparse
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from math import isclose
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, PositiveInt

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.layout_profile import (
    MAX_RECORDS,
    WORKBOOK_EXTENSIONS,
    Known,
    LayoutProfile,
    LayoutRefusal,
    Proposal,
    column_letters,
    execute,
    fingerprint_layout,
    match,
    preview_samples,
)
from app.core.layout_profile.columns import AnalyteColumn
from app.core.layout_profile.proposal import Answer, profile_fields
from app.core.record_producers import ParseResult, RawRecord
from scripts.proposer_cases import Case, Reading, Selection, examples, pilot_cases
from tests.layout_profile_fixtures import (
    PROTOTYPE,
    Score,
    attempt,
    attempt_survey,
    attempt_workbook,
    reach,
    score,
)
from tests.synth_layout_fixtures import matched

type Index = tuple[str, int]
type Attempt = Proposal | LayoutRefusal
type Mark = bool | None


class Example(BaseModel):
    file: str
    vessel: PositiveInt
    previous: Known[str] | None


class Draft(BaseModel, extra="forbid"):
    file: str
    vessel: PositiveInt
    layout: LayoutProfile | None = None
    proposal: Proposal | None = None
    refusal: str | None = None
    answers: dict[str, Answer] = Field(default_factory=dict)
    assistance: Literal["unaided", "question-assisted", "answer-key-assisted"] = "unaided"
    meanings: dict[str, str] = Field(default_factory=dict)
    units: dict[str, str | None] = Field(default_factory=dict)

    def attempt(self) -> Attempt | None:
        if sum(item is not None for item in (self.layout, self.proposal, self.refusal)) > 1:
            raise ValueError(f"{self.file} vessel {self.vessel} has conflicting drafts")
        if self.refusal is not None:
            return LayoutRefusal(self.refusal, self.refusal, {})
        if self.layout:
            return Proposal(profile_fields(self.layout), (), {})
        return self.proposal


@dataclass(frozen=True)
class Result:
    mode: str
    outcome: str
    fields: Score | None
    layout: bool
    meaning: Mark
    units: Mark
    unread: Mark
    compatible: Mark
    second: Mark


def _read(data: bytes, layout: LayoutProfile, zone: str | None) -> ParseResult | None:
    if layout.target == "samples":
        try:
            return preview_samples(data, layout, zone, limit=MAX_RECORDS)
        except LayoutRefusal:
            return None
    result = execute(data, layout, timezone=zone)
    return result if result["success"] else None


def _channel(record: RawRecord) -> tuple[str, str | None]:
    source = record["channel_descriptor"]
    label = source["tag"] or source["header"]
    assert label is not None
    return label, source["unit"]


def _matches_reading(record: RawRecord, expected: Reading) -> bool:
    source = record["channel_descriptor"]
    position = record["column_position"]
    if source.get("sheet") is None:
        if position + 1 != expected.column:
            return False
    elif source["column"] != column_letters(expected.column - 1):
        return False
    if isinstance(expected.time, datetime):
        same_time = record["ts_utc"] == expected.time
    else:
        same_time = record["ts_utc"] is None and isclose(
            record["time_hours"], expected.time, rel_tol=0, abs_tol=1e-10
        )
    return (
        record["row_index"] + 1 == expected.row
        and record["time_column_position"] - position == expected.time_column - expected.column
        and _channel(record) == (expected.channel, expected.unit)
        and same_time
        and record["value_numeric"] == expected.value
    )


def _matches_key(read: ParseResult, key: Selection) -> bool:
    rows = read["raw_records"]
    expected = sorted(key.readings, key=lambda point: (point.row, point.column))
    accounting = read["metadata"]["accounting"]
    return (
        accounting.get("sheet") == key.sheet
        and accounting["unread_row_numbers"] == key.unread
        and len(rows) == len(expected)
        and all(_matches_reading(row, point) for row, point in zip(rows, expected, strict=True))
    )


def _repeat(
    case: Case, profile: LayoutProfile | None, first: ParseResult | None
) -> tuple[Mark, Mark]:
    if case.held_out is None:
        return None, None
    key = case.held_out_key
    failed = (False, None if key is None else False)
    if not profile or not first:
        return failed
    known = Known("draft", profile, fingerprint_layout(first["metadata"]["layout_signature"]))
    survey = (
        attempt_survey(case.held_out) if case.file.lower().endswith(WORKBOOK_EXTENSIONS) else None
    )
    if isinstance(survey, LayoutRefusal) or not match(case.held_out, [known], survey=survey).exact:
        return failed
    later = _read(case.held_out, profile, case.timezone)
    if not later or not later["raw_records"]:
        return failed

    def channels(read: ParseResult) -> set[tuple[str, str | None]]:
        return {_channel(r) for r in read["raw_records"]}

    compatible = channels(first) == channels(later)
    return compatible, None if key is None else _matches_key(later, key)


def evaluate(case: Case, saved: Draft | None = None) -> Result:
    """Use only the example to draft. Record any later use of the key as assistance."""
    mode = "unaided"
    workbook = case.file.lower().endswith(WORKBOOK_EXTENSIONS)
    supplied = None
    if saved is not None:
        candidate = saved.attempt()
        supplied = saved.answers
        mode = saved.assistance
        if supplied and mode == "unaided":
            mode = "question-assisted"
    else:
        known = case.previous
        selected = None
        if known:
            found = matched(case.data, [known], workbook=workbook)
            if known.key in found.exact:
                selected = known.layout
            elif known.key in found.partial:
                selected = found.partial[known.key].layout
        if selected:
            candidate = Proposal(profile_fields(selected), (), {})
        elif workbook:
            survey = attempt_survey(case.data)
            if isinstance(survey, LayoutRefusal):
                candidate = survey
            elif case.layout:
                moved, candidate = reach(case.data, survey, case.layout)
                if moved in ("group", "offered"):
                    mode = "answer-key-assisted"
            else:
                candidate = attempt_workbook(case.data, survey)
        else:
            candidate = attempt(case.data)
        if isinstance(candidate, Proposal) and candidate.questions and case.layout:
            mode = "answer-key-assisted"

    fields = score(candidate, case.layout, supplied=supplied) if candidate else None
    resolved = fields.resolved if fields else None
    read = _read(case.data, resolved, case.timezone) if resolved else None
    exact = bool(case.layout and resolved == case.layout and read and read["raw_records"])
    if candidate is None:
        mode = outcome = "absent"
    elif isinstance(candidate, LayoutRefusal):
        mode = "refused"
        exact = case.layout is None
        outcome = "flagged" if exact else "missed"
    elif candidate.questions and resolved is None:
        outcome = "unanswered"
    elif exact:
        outcome = "right"
    else:
        outcome = "partial" if fields and fields.right else "wrong"
    # Sample previews merge declared and file units, losing which supplied each unit.
    declared_units = case.layout is not None and any(
        isinstance(column, AnalyteColumn) and column.unit is not None
        for column in case.layout.columns
    )
    stated = dict(map(_channel, read["raw_records"])) if read else {}
    units = stated | (saved.units if saved else {})
    meanings = saved.meanings if saved else {}
    accounting = read["metadata"]["accounting"] if read else {}
    compatible, second = (
        (None, None) if declared_units else _repeat(case, resolved if exact else None, read)
    )
    return Result(
        mode,
        outcome,
        fields,
        exact,
        None
        if case.meanings is None
        else bool(read and meanings == case.meanings and meanings.keys() <= stated.keys()),
        None
        if case.units is None or declared_units
        else bool(read and units == case.units and units.keys() == stated.keys()),
        None if case.unread is None else accounting.get("unread_row_numbers") == case.unread,
        compatible,
        second,
    )


def _drafts(path: Path) -> dict[Index, Draft]:
    drafts: dict[Index, Draft] = {}
    for line in path.read_bytes().splitlines():
        draft = Draft.model_validate_json(line)
        key = draft.file, draft.vessel
        if key in drafts:
            raise ValueError(f"Duplicate draft for {key}")
        drafts[key] = draft
    return drafts


def _rate(values: Iterable[Mark]) -> str:
    scored = [value for value in values if value is not None]
    return f"{sum(scored)}/{len(scored)}" if scored else "unscored"


def report(cases: Iterable[Case], drafts: dict[Index, Draft] | None) -> int:
    groups: dict[tuple[str, str], list[Result]] = defaultdict(list)
    seen: set[Index] = set()
    for case in cases:
        key = case.file, case.vessel
        if key in seen:
            raise ValueError(f"Duplicate case for {key}")
        seen.add(key)
        saved = (
            None if drafts is None else drafts.get(key, Draft(file=case.file, vessel=case.vessel))
        )
        result = evaluate(case, saved)
        revision = "next" if case.previous else "first"
        groups[(f"{case.group} ({revision})", result.mode)].append(result)
        if case.corrections is not None or case.seconds is not None:
            corrections = case.corrections if case.corrections is not None else "unscored"
            seconds = case.seconds if case.seconds is not None else "unscored"
            print(
                f"{case.file} vessel {case.vessel} | corrections {corrections} "
                f"| approval seconds {seconds}"
            )
    if drafts is not None and drafts.keys() - seen:
        raise ValueError(f"Unknown file or vessel: {drafts.keys() - seen}")
    print(
        "| Group | Mode | Cases | Outcomes | Layout | Meaning | Units | Unread | Compatibility | "
        "Second | Fields right/wrong/open | Questions/answerable | Prototype |"
    )
    print("| --- | --- | ---: | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    every = [row for rows in groups.values() for row in rows]
    for (name, mode), rows in [*groups.items(), (("Total", "all"), every)]:
        outcomes = ", ".join(f"{n} {k}" for k, n in Counter(row.outcome for row in rows).items())
        dimensions = [
            _rate(getattr(row, field) for row in rows)
            for field in ("layout", "meaning", "units", "unread", "compatible", "second")
        ]
        counts = [
            str(sum(getattr(row.fields, key) for row in rows if row.fields))
            for key in ("right", "wrong", "open", "asked", "answerable")
        ]
        print(
            "| "
            + " | ".join(
                [
                    name,
                    mode,
                    str(len(rows)),
                    outcomes,
                    *dimensions,
                    "/".join(counts[:3]),
                    "/".join(counts[3:]),
                    PROTOTYPE.get(name.removesuffix(" (first)"), "—"),
                ]
            )
            + " |"
        )
    return int(any(not result.layout for result in every))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--drafts", type=Path)
    parser.add_argument("--ledger", type=Path)
    parser.add_argument("--inputs", type=Path)
    args = parser.parse_args()
    cases = pilot_cases(args.ledger) if args.ledger else examples()
    if args.inputs:
        args.inputs.mkdir(parents=True)
        index = []
        for case in cases:
            path = args.inputs / case.file
            if path.exists() and path.read_bytes() != case.data:
                raise ValueError(f"Conflicting examples for {case.file}")
            path.write_bytes(case.data)
            index.append(Example(file=case.file, vessel=case.vessel, previous=case.previous))
        with (args.inputs / "cases.jsonl").open("x") as stream:
            for example in sorted(index, key=lambda item: (item.file, item.vessel)):
                print(example.model_dump_json(), file=stream)
        return 0
    return report(cases, _drafts(args.drafts) if args.drafts else None)


if __name__ == "__main__":
    raise SystemExit(main())
