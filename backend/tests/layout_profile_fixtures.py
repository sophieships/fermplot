"""Hand-written layout profiles, readouts and the proposer's score against them."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.layout_profile.grammar import LayoutProfile, parse_profile
from app.core.layout_profile.proposal import Answer, Proposal, Question, answer, profile_fields
from app.core.layout_profile.proposer import propose
from app.core.layout_profile.refusal import LayoutRefusal

STRESS_FIXTURES = Path(__file__).parent / "fixtures" / "intake_stress"
HOURS = {"role": "time", "time": {"kind": "elapsed", "unit": "h"}}
SERIES_KEY = {"role": "series_key"}
TAG = {"role": "tag"}
SAMPLE_CODE = {"role": "sample_code"}
DAYS = {"kind": "elapsed", "unit": "d"}
HMS = {"kind": "elapsed_hms"}
_LONG = {"shape": "long", "units": "none"}
OUTCOMES = ("right", "answered", "flagged", "missed", "silent")
_ABSENT = object()


def value(time_column: int = 0) -> dict[str, Any]:
    """Return a value column read against the time column at ``time_column``."""
    return {"role": "value", "time_column": time_column}


def labelled(series: Any, time_column: int = 0) -> dict[str, Any]:
    """Return a value column of the series labelled ``series``."""
    return {**value(time_column), "series": series}


def timestamp(form: str = "iso8601") -> dict[str, Any]:
    """Return a timestamp time column in ``form``."""
    return {"role": "time", "time": {"kind": "timestamp", "format": form}}


def analyte(metric: str, unit: str | None = None) -> dict[str, Any]:
    """Return an analyte column of ``metric``, with the unit the profile declares."""
    return {"role": "analyte", "metric": metric, "unit": unit}


def document(
    find: list[str],
    columns: list[dict[str, Any]],
    *,
    encoding: str = "utf-8",
    delimiter: str = "comma",
    units: str = "in_header",
    decimal: str = ".",
    missing: tuple[str, ...] = (),
    shape: str = "wide",
    series: str | None = None,
    target: str = "timeseries",
) -> dict[str, Any]:
    """Return a grammar 1 profile document."""
    return {
        "grammar_version": 1,
        "container": {"kind": "delimited", "encoding": encoding, "delimiter": delimiter},
        "header": {"find": find},
        "units": units,
        "number": {"decimal": decimal, "missing": list(missing)},
        "columns": columns,
        "shape": shape,
        "series": None if series is None else {"select": series},
        "target": target,
    }


def profile(find: list[str], columns: list[dict[str, Any]], **fields: Any) -> LayoutProfile:
    """Return the parsed profile of :func:`document`."""
    return parse_profile(json.dumps(document(find, columns, **fields)))


CONTROLLER_GERMAN = document(
    ["Datum", "Temp (°C)", "pH", "DO (%)"],
    [timestamp("dd.mm.yyyy hh:mm:ss"), value(), value(), value()],
    encoding="cp1252",
    delimiter="semicolon",
    decimal=",",
)
PREAMBLE_UNITS_ROW = document(
    ["Time", "Temperature", "DO", "Comment"],
    [HOURS, value(), value(), {"role": "unread", "reason": "comment"}],
    units="row_below_header",
    missing=("--",),
)
LONG_VESSELS = document(
    ["Timestamp", "Vessel", "Tag", "Value", "Unit"],
    [timestamp(), SERIES_KEY, TAG, value(), {"role": "unit"}],
    shape="long",
    units="none",
    series="V2",
)


def _stress_answers() -> dict[str, tuple[LayoutProfile, ...]]:
    temp = "Temperature (°C)"
    tidy = profile(["Time (h)", temp], [HOURS, value()])
    three = ["Time (h)", temp, "DO (%)"]
    long = profile(["timestamp", "tag name", "value"], [timestamp(), TAG, value()], **_LONG)
    vessels = ["Time (h)", "Vessel", temp]
    vendor = ["Time (h)", "pO2", "DO.PV", "STIRR [rpm]", "Temp.PV [°C]", "pH.Value"]
    return {
        "control_tidy.csv": (tidy,),
        "decimal_comma_partial.csv": (profile(three, [HOURS, value(), value()], decimal=","),),
        "elapsed_decimal_days.csv": (
            profile(["Time (d)", temp], [{"role": "time", "time": DAYS}, value()]),
        ),
        "elapsed_hms.csv": (profile(["Time (h)", temp], [{"role": "time", "time": HMS}, value()]),),
        "elapsed_hms_partial.csv": (),
        "long_distinct_times.csv": (long,),
        "long_same_time.csv": (long,),
        "metadata_6_lines.csv": (tidy,),
        "metadata_6_rectangular.csv": (profile(three, [HOURS, value(), value()]),),
        "semicolon_decimal_comma.csv": (
            profile(["Time (h)", temp], [HOURS, value()], delimiter="semicolon", decimal=","),
        ),
        "several_vessels_numeric.csv": tuple(
            profile(vessels, [HOURS, SERIES_KEY, value()], series=key) for key in ("1", "2")
        ),
        "several_vessels_relative.csv": tuple(
            profile(vessels, [HOURS, SERIES_KEY, value()], series=key) for key in ("V1", "V2")
        ),
        "several_vessels_timestamp.csv": tuple(
            profile(["timestamp", "Vessel", temp], [timestamp(), SERIES_KEY, value()], series=key)
            for key in ("V1", "V2")
        ),
        "side_by_side.csv": (
            profile(["Time (h)", temp, "Time (h)", "DO (%)"], [HOURS, value(0), HOURS, value(2)]),
        ),
        "timestamp_german.csv": (
            profile(["timestamp", temp], [timestamp("dd.mm.yyyy hh:mm:ss"), value()]),
        ),
        "timestamp_us_ampm.csv": (
            profile(["timestamp", temp], [timestamp("mm/dd/yyyy hh:mm:ss am/pm"), value()]),
        ),
        "units_row.csv": (
            profile(
                ["Time (h)", "Temperature", "DO"],
                [HOURS, value(), value()],
                units="row_below_header",
            ),
        ),
        "utf8_tab.csv": (profile(["Time (h)", temp], [HOURS, value()], delimiter="tab"),),
        "utf16le_bom_tab.csv": (
            profile(["Time (h)", temp], [HOURS, value()], delimiter="tab", encoding="utf-16"),
        ),
        "vendor_headers.csv": (profile(vendor, [HOURS, *(value() for _ in vendor[1:])]),),
    }


def stress_bytes(name: str) -> bytes:
    """Return the bytes of one text intake stress fixture."""
    return (STRESS_FIXTURES / name).read_bytes()


def readings(result: dict[str, Any]) -> list[tuple[Any, ...]]:
    """Return each record as (row index, channel, unit, hours, UTC instant, value)."""
    return [
        (
            record["row_index"],
            record["column_name"],
            record["unit_raw"],
            record["time_hours"],
            None if record["ts_utc"] is None else record["ts_utc"].isoformat(),
            record["value_numeric"],
        )
        for record in result["raw_records"]
    ]


STRESS_ANSWERS = _stress_answers()
# The 2026-11-11 bootstrap prototype's outcome on each text stress fixture.
PROTOTYPE = (
    dict.fromkeys(STRESS_ANSWERS, "right")
    | dict.fromkeys(
        (
            "metadata_6_lines.csv",
            "metadata_6_rectangular.csv",
            "long_distinct_times.csv",
            "long_same_time.csv",
            "several_vessels_numeric.csv",
            "several_vessels_relative.csv",
            "several_vessels_timestamp.csv",
        ),
        "answered",
    )
    | {"elapsed_hms_partial.csv": "flagged", "timestamp_us_ampm.csv": "missed"}
)


@dataclass(frozen=True)
class Score:
    """How one proposal fared against one answer profile.

    Attributes:
        right: Answer fields the draft settled to the answer's value.
        wrong: Settled draft fields whose value is not the answer's.
        open: Answer fields the draft leaves to a question.
        asked: The questions the proposal asks.
        answerable: The questions an option of which the answer profile gives.
        outcome: ``right`` with no question and no wrong field; ``answered`` when the
            answers give the answer profile; ``flagged`` when there is no answer profile
            and the proposer refused or asked; ``missed`` when there is one and it
            refused, or no answers give it; ``silent`` when it asked nothing and is wrong.
    """

    right: int
    wrong: int
    open: int
    asked: int
    answerable: int
    outcome: str


def answer_from(question: Question, target: Mapping[str, Any]) -> Answer | None:
    """Return the answer the target profile's fields give a question, or None if none does."""
    if question.per_column:
        chosen = {}
        for column in question.columns:
            path = f"columns.{column}"
            fits = [o.id for o in question.options if o.sets.get(path, _ABSENT) == target.get(path)]
            if not fits:
                return None
            chosen[column] = fits[0]
        return chosen
    for option in question.options:
        sets = option.sets.items()
        if sets and all(target.get(path, _ABSENT) == value for path, value in sets):
            return option.id
    return None


def score(proposal: Proposal | LayoutRefusal, profile: LayoutProfile | None) -> Score:
    """Return how a proposal, or the proposer's refusal, fared against an answer profile."""
    target = {} if profile is None else profile_fields(profile)
    if isinstance(proposal, LayoutRefusal):
        return Score(0, 0, len(target), 0, 0, "flagged" if profile is None else "missed")
    questions = proposal.questions
    touched = {path for q in questions for o in q.options for path in o.sets}
    touched |= {f"columns.{column}" for q in questions for column in q.columns}
    settled = {path: v for path, v in proposal.fields.items() if path not in touched}
    right = sum(settled.get(path, _ABSENT) == value for path, value in target.items())
    wrong = sum(target.get(path, _ABSENT) != value for path, value in settled.items() if target)
    answers = {q.id: given for q in questions if (given := answer_from(q, target)) is not None}
    if not questions:
        exact = profile is not None and right == len(target) and not wrong
        outcome = "right" if exact else "silent"
    elif profile is None:
        outcome = "flagged"
    elif len(answers) < len(questions):
        outcome = "missed"
    else:
        try:
            answered = profile_fields(answer(proposal, answers)) == target
        except LayoutRefusal:
            answered = False
        outcome = "answered" if answered else "missed"
    open_fields = sum(path not in settled for path in target)
    return Score(right, wrong, open_fields, len(questions), len(answers), outcome)


def attempt(data: bytes) -> Proposal | LayoutRefusal:
    """Return the proposal for a file's bytes, or the refusal the proposer raised."""
    try:
        return propose(data)
    except LayoutRefusal as refusal:
        return refusal


def stress_scores() -> dict[str, list[Score]]:
    """Return the score of every answer profile of every text stress fixture, by fixture."""
    scores = {}
    for name, profiles in sorted(STRESS_ANSWERS.items()):
        proposal = attempt(stress_bytes(name))
        scores[name] = [score(proposal, profile) for profile in profiles or (None,)]
    return scores


def file_outcome(scores: Iterable[Score]) -> str:
    """Return a file's outcome: the worst of its answer profiles' outcomes."""
    return max((s.outcome for s in scores), key=OUTCOMES.index)
