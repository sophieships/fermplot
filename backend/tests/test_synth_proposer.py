"""Score the proposer's work on the example and the next export separately."""

from dataclasses import replace

import pytest

from app.core.layout_profile import Proposal
from scripts.proposer_cases import Case, Pilot, generated, pilot_cases
from scripts.proposer_score import Draft, _drafts, evaluate, report
from scripts.synth_data.layouts import Layout
from scripts.synth_data.run_table import RunTable
from tests.layout_profile_fixtures import (
    HOURS,
    STRESS_ANSWERS,
    attempt,
    profile,
    stress_bytes,
    value,
)
from tests.synth_layout_fixtures import preview as preview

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
        outcomes = [
            evaluate(case, Draft(file=case.file, vessel=case.vessel, layout=case.layout))
            for case in cases
        ]
    else:
        outcomes = [evaluate(case) for case in cases]
    assert all(row.layout and row.second and row.units and row.unread for row in outcomes)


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
    assert "unaided | 1 | 1 right | 1/1 | 0/1 | 1/1 | unscored | 0/1" in table
    assert "corrections 2 | approval seconds 60" in table
    ledger.write_text(
        key.model_dump_json() + "\n" + key.model_copy(update={"file": "b.csv"}).model_dump_json()
    )
    with pytest.raises(ValueError, match="reuses bytes"):
        pilot_cases(ledger)
