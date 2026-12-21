"""Score the proposer's work on the example and the next export separately."""

import json
from dataclasses import replace

import pytest

from app.core.layout_profile import Known, Proposal
from scripts.proposer_cases import Case, Pilot, Reading, Selection, generated, pilot_cases
from scripts.proposer_score import Draft, _drafts, evaluate, main, report
from scripts.synth_data.layouts import Layout
from scripts.synth_data.run_table import EPOCH, Clock, RunTable
from tests.layout_profile_fixtures import (
    DAYS,
    HOURS,
    STRESS_ANSWERS,
    attempt,
    labelled,
    profile,
    stress_bytes,
    value,
)
from tests.synth_layout_fixtures import preview as preview
from tests.workbook_fixtures import Sheet, sheet_profile, workbook

pytestmark = pytest.mark.synth


@pytest.mark.parametrize("layout", Layout, ids=lambda layout: layout.value)
def test_every_vessel_on_both_exports(layout: Layout, preview: list[RunTable]) -> None:
    cases = list(generated(preview, layout))
    assert cases
    if layout in (Layout.VESSELS_SIDE_BY_SIDE, Layout.VESSEL_BLOCKS):
        first, other = cases[:2]
        wrong = Draft(file=first.file, vessel=first.vessel, layout=other.layout)
        mismatch = evaluate(first, wrong)
        assert mismatch.outcome == "partial" and not mismatch.second
        wrong_vessel = evaluate(replace(first, layout=other.layout), wrong)
        assert wrong_vessel.layout and wrong_vessel.compatible and not wrong_vessel.second
        outcomes = [
            evaluate(case, Draft(file=case.file, vessel=case.vessel, layout=case.layout))
            for case in cases
        ]
    else:
        outcomes = [evaluate(case) for case in cases]
    assert all(row.layout and row.second and row.units and row.unread for row in outcomes)


def test_a_previous_approval_does_not_hide_a_refused_workbook() -> None:
    previous = sheet_profile(["Time (h)", "Mass (g)"], [HOURS, value()], sheet="A")
    case = Case(
        "a.xlsx",
        1,
        "workbook",
        workbook({"A": Sheet([["text"]])}),
        None,
        previous=Known("prior", previous, "d" * 64),
    )
    result = evaluate(case)
    assert result.mode == "refused" and result.outcome == "flagged"


def test_saved_drafters_get_only_the_example_and_previous_approval(tmp_path, monkeypatch) -> None:
    prior = profile(["Time (h)", "Mass (g)"], [HOURS, value()])
    layout = profile(["Time (h)", "Weight (g)"], [HOURS, value()])
    example = b"Time (h),Weight (g)\n0,1\n"
    (tmp_path / "a.csv").write_bytes(example)
    (tmp_path / "b.csv").write_bytes(b"Time (h),Weight (g)\n0,2\n")
    case = Pilot(
        file="a.csv",
        vessel=1,
        source="site",
        software="reader",
        version="1",
        layout=layout,
        held_out="b.csv",
        previous=Known("prior", prior, "f" * 64),
    )
    ledger = tmp_path / "private.jsonl"
    ledger.write_text(case.model_dump_json())
    inputs = tmp_path / "inputs"
    monkeypatch.setattr(
        "sys.argv", ["proposer_score", "--inputs", str(inputs), "--ledger", str(ledger)]
    )
    assert main() == 0
    assert sorted(p.name for p in inputs.iterdir()) == ["a.csv", "cases.jsonl"]
    assert (inputs / "a.csv").read_bytes() == example
    index = json.loads((inputs / "cases.jsonl").read_text())
    assert set(index) == {"file", "vessel", "previous"}
    assert index["previous"]["layout"]["header"]["find"] == ["Time (h)", "Mass (g)"]


def test_key_matches_elapsed_hours_by_physical_cell_in_any_order() -> None:
    layout = profile(
        ["Time (d)", "Mass (g)", "pH"], [{"role": "time", "time": DAYS}, value(), value()]
    )
    first = b"Time (d),Mass (g),pH\n0,2,7\n"
    key = Selection(
        sheet=None,
        unread=[],
        readings=[
            Reading(2, 3, 1, "pH", None, 2.4, 6),
            Reading(2, 2, 1, "Mass (g)", "g", 2.4, 3),
        ],
    )
    case = Case(
        "a.csv",
        1,
        "days",
        first,
        layout,
        held_out=b"Time (d),Mass (g),pH\n0.1,3,6\n",
        held_out_key=key,
    )
    draft = Draft(file=case.file, vessel=1, layout=layout)
    assert evaluate(case, draft).second
    changed = replace(case, held_out=b"Time (d),Mass (g),pH\n0.100000001,3,6\n")
    assert evaluate(changed, draft).second is False


def test_saved_answers_and_missing_drafts_stay_in_the_denominator(tmp_path, capsys) -> None:
    name = "elapsed_hms.csv"
    data = stress_bytes(name)
    case = Case("a.csv", 1, "hours", data, STRESS_ANSWERS[name][0])
    assert evaluate(case).mode == "answer-key-assisted"
    proposal = attempt(data)
    assert isinstance(proposal, Proposal)
    blank = Draft(file="a.csv", vessel=1, proposal=proposal)
    answered = Draft(file="a.csv", vessel=2, proposal=proposal, answers={"q1": {0: "elapsed_hms"}})
    path = tmp_path / "drafts.jsonl"
    path.write_text(blank.model_dump_json() + "\n" + answered.model_dump_json())
    assert report([replace(case, vessel=i) for i in (1, 2, 3)], _drafts(path)) == 1
    table = capsys.readouterr().out
    assert "unaided | 1 | 1 unanswered | 0/1" in table
    assert "question-assisted | 1 | 1 right | 1/1" in table
    assert "absent | 1 | 1 absent | 0/1" in table
    assert "1/3 | unscored | unscored" in table


def test_pilot_groups_and_scores_a_unit_change_apart_from_the_example(tmp_path, capsys) -> None:
    (tmp_path / "a.csv").write_text("Time (h),Mass (g)\n0,1\n1,2\n")
    (tmp_path / "b.csv").write_text("Time (h),Mass (kg)\n0,3\n1,4\n")
    ledger = tmp_path / "pilot.jsonl"
    key = Pilot.model_validate(
        dict(
            file="a.csv",
            vessel=1,
            source="plant",
            software="exporter",
            version="3",
            layout=profile(["Time (h)", "Mass (g)"], [HOURS, value(0)]),
            held_out="b.csv",
            units={"Mass (g)": "g"},
            meanings={"Mass (g)": "Mass"},
            corrections=2,
            proposed_at="2026-01-01T00:00:00Z",
            approved_at="2026-01-01T00:01:00Z",
        )
    )
    ledger.write_text(key.model_dump_json())
    cases = pilot_cases(ledger)
    report(cases, None)
    table = capsys.readouterr().out
    assert "plant / exporter / 3 (first)" in table
    assert "unaided | 1 | 1 right | 1/1 | 0/1 | 1/1 | unscored | 0/1 | unscored" in table
    assert "corrections 2 | approval seconds 60" in table
    ledger.write_text(
        key.model_dump_json() + "\n" + key.model_copy(update={"file": "b.csv"}).model_dump_json()
    )
    with pytest.raises(ValueError, match="reuses bytes"):
        pilot_cases(ledger)


def test_repeat_checks_every_twin_reading_even_when_channels_match() -> None:
    clock = Clock("Time (h)", ("Mass (g)",), (0, 1, 1, 2), ((1,), (2,), (2,), (3,)))
    case = next(generated([RunTable("A", EPOCH, (clock,), {})], Layout.TIDY))
    draft = Draft(file=case.file, vessel=1, layout=case.layout)
    assert evaluate(case, draft).second
    header = b"Time (h),Mass (g)\n"
    rows = b"0,1.083\n1,2.153\n1,2.153\n2,3.223\n"
    for changed in (
        b"ID,A\n" + header + rows,
        header + rows.replace(b"2.153", b"82"),
        header + rows.replace(b"1,", b"1.5,"),
        header + rows.replace(b"1,2.153\n", b"", 1),
        header + rows + b"2,3.223\n",
    ):
        result = evaluate(replace(case, held_out=changed), draft)
        assert result.second is False
        assert result.compatible


@pytest.mark.parametrize(
    ("identifiers", "reading", "correct"),
    [
        (b"Logger ID,A,Logger ID,B", Reading(3, 2, 1, "pH", None, 1, 7.2), True),
        (b"Logger ID,B,Logger ID,A", Reading(3, 4, 3, "pH", None, 1, 7.2), False),
    ],
    ids=["same-order", "swapped-loggers"],
)
def test_identical_readings_do_not_hide_a_logger_swap(identifiers, reading, correct) -> None:
    layout = profile(
        ["Time (h)", "pH"] * 2,
        [HOURS, labelled("A"), HOURS, labelled("B", 2)],
        series="A",
    )
    header = b"\nTime (h),pH,Time (h),pH\n"
    case = Case(
        "first.csv",
        1,
        "loggers",
        b"Logger ID,A,Logger ID,B" + header + b"0,6.1,0,7.1\n",
        layout,
        held_out=identifiers + header + b"1,7.2,1,7.2\n",
        held_out_key=Selection(sheet=None, unread=[], readings=[reading]),
    )
    result = evaluate(case, Draft(file=case.file, vessel=1, layout=layout))
    assert result.compatible
    assert result.second is correct


def test_pilot_checks_the_intended_sheet_and_physical_column(tmp_path) -> None:
    unit = "a" * 50 + "b"
    channel = f"Mass ({unit})"
    header = ["Time (h)", channel]
    layout = sheet_profile(header, [HOURS, value()], sheet="A")
    (tmp_path / "a.xlsx").write_bytes(workbook({"A": Sheet([header, [0, 1], [1, 2]])}))
    rows = [header, [0, 3], [1, 4]]
    (tmp_path / "b.xlsx").write_bytes(
        workbook({"A": Sheet(rows, left=1), "B": Sheet(rows, left=1)})
    )
    ledger = tmp_path / "pilot.jsonl"
    pilot = Pilot(
        file="a.xlsx",
        vessel=1,
        source="site",
        software="reader",
        version="1",
        layout=layout,
        held_out="b.xlsx",
    )
    draft = Draft(file="a.xlsx", vessel=1, layout=layout)
    ledger.write_text(pilot.model_dump_json())
    unkeyed = evaluate(pilot_cases(ledger)[0], draft)
    assert unkeyed.compatible and unkeyed.second is None
    for sheet, column, correct in (("A", 3, True), ("B", 3, False), ("A", 2, False)):
        source = dict(column=column, time_column=column - 1, channel=channel, unit=unit)
        key = {
            "sheet": sheet,
            "unread": [],
            "readings": [
                dict(row=2, time=0, value=3, **source),
                dict(row=3, time=1, value=4, **source),
            ],
        }
        ledger.write_text(json.dumps({**pilot.model_dump(mode="json"), "held_out_key": key}))
        result = evaluate(pilot_cases(ledger)[0], draft)
        assert result.compatible
        assert result.second is correct

    key["readings"][0]["time"] = "2026-01-01T00:00:01.0000009Z"
    ledger.write_text(json.dumps({**pilot.model_dump(mode="json"), "held_out_key": key}))
    with pytest.raises(ValueError, match="microsecond"):
        pilot_cases(ledger)
