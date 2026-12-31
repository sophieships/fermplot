import json
import shutil
from decimal import Decimal

import pytest

from tests.proving_ground.browser import brief
from tests.proving_ground.generate import Answer, Point, Truth
from tests.proving_ground.manifest import LABS, Metric, Omission, load
from tests.proving_ground.score import Attempt, Screen, Submission, Table, grade, report
from tests.proving_ground.stored import Stored


@pytest.fixture
def trial():
    point = Point(
        vessel="V02", metric="Ethanol", unit="g/L", value=31.254, time=24, row=5, column=3
    )
    answer = Answer(vessel="V02", metric="Ethanol", unit="g/L", value=31.2542, tolerance=0.001)
    truth = Truth(answers=[answer], left_out=[], readings={"data.csv": [point]})
    table = Table(label="Ethanol concentration", unit="g/L", value=Decimal("31.25"))
    screen = Screen(url="/runs/second", image="screen-1.png", step="Table", text="", table=table)
    attempt = Attempt(
        answers=[Submission(vessel="V02", metric="Ethanol", unit="g/L", value=Decimal("31.25"))],
        questions=["Which flask?"],
        stuck=None,
        screens=[screen],
    )
    check = Stored(status="read", expected=1, read=1, selected=[point], runs={"V02": "second"})
    catalog = {"Ethanol": Metric(code="ethanol_conc", label="Ethanol concentration", unit="g/L")}
    return truth, attempt, {"data.csv": check}, catalog


def test_display_precision_does_not_relax_stored_tolerance(trial):
    assert grade(*trial)["outcome"] == "finished"
    check = trial[2]["data.csv"]
    check.selected[0] = check.selected[0].model_copy(update={"value": 31.251})
    assert grade(*trial)["outcome"] == "wrong number"


@pytest.mark.parametrize(
    ("display", "outcome"),
    [
        ("86.74", "finished"),
        ("86.7", "finished"),
        ("87", "wrong number"),
        ("86.73", "wrong number"),
        ("86.740", "wrong number"),
    ],
)
def test_table_rounding_uses_the_displayed_precision(trial, display, outcome):
    truth, attempt, imports, _ = trial
    truth.answers[0].value = 86.736379
    check = imports["data.csv"]
    check.selected[0] = check.selected[0].model_copy(update={"value": 86.7364})
    table = attempt.screens[0].table
    assert table
    table.value = attempt.answers[0].value = Decimal(display)
    assert grade(*trial)["outcome"] == outcome


def test_only_the_requested_run_table_can_substantiate_an_answer(trial):
    trial[1].screens[0].url = "/runs/first"
    assert grade(*trial)["outcome"] == "wrong number"
    trial[1].screens[0].url = "/runs/second"
    table = trial[1].screens[0].table
    assert table is not None
    table.unit = "mg/L"
    assert grade(*trial)["outcome"] == "wrong number"


def test_omissions_require_product_accounting_and_include_lost_ids(trial):
    trial[0].left_out = [Omission(file="data.csv", at="4", reason="missing time")]
    assert grade(*trial)["outcome"] == "stuck"
    trial[2]["data.csv"].unread = ["4"]
    assert grade(*trial)["outcome"] == "finished"
    trial[2]["data.csv"].lost_samples = ["V02-S01"]
    assert grade(*trial)["outcome"] == "stuck"


def test_silent_damage_takes_priority_over_incomplete_answers(trial):
    trial[1].answers.clear()
    trial[2]["data.csv"].status = "silently wrong import"
    assert grade(*trial)["outcome"] == "silently wrong import"


def test_failed_attempts_are_recorded_separately(tmp_path, trial):
    (tmp_path / "revision.json").write_text('{"commit":"abc","dirty":true}')
    names = ["bad", "late", "driver"]
    for name in names:
        folder = tmp_path / name
        folder.mkdir()
        shutil.copyfile(LABS / "yeast" / "lab.toml", folder / "lab.toml")
        (folder / "truth.json").write_text(trial[0].model_dump_json())
    bad = trial[1].model_dump(mode="json")
    bad["answers"][0]["value"] = "NaN"
    (tmp_path / "bad" / "attempt.json").write_text(json.dumps(bad))
    (tmp_path / "driver" / "attempt.json").write_text('{"error":"cannot click"}')
    assert report(tmp_path, names, {})
    results = json.loads((tmp_path / "scoreboard.json").read_text())["labs"]
    assert [r["outcome"] for r in results.values()] == ["runner error"] * 3
    assert "finite" in results["bad"]["message"]
    assert "timed out" in results["late"]["message"]
    assert "cannot click" in (tmp_path / "scoreboard.html").read_text()


def test_brief_resolves_a_recipe_without_answer_values_or_tolerances(tmp_path):
    lab = load(LABS / "yeast")
    lab.metrics.clear()
    requests = brief(lab, tmp_path)["requested"]
    assert requests[2] == {
        "vessel": "V02",
        "metric": "Ethanol",
        "code": "ethanol_conc",
        "label": "Ethanol concentration",
        "unit": "g/L",
    }


def test_four_significant_figures_and_unavailable_cells(trial):
    truth, attempt, imports, _ = trial
    truth.answers[0].value = 12345
    imports["data.csv"].selected[0] = (
        imports["data.csv"].selected[0].model_copy(update={"value": 12345})
    )
    table = attempt.screens[0].table
    assert table
    table.value = attempt.answers[0].value = Decimal("12340")
    assert grade(*trial)["outcome"] == "finished"
    table.value = attempt.answers[0].value = Decimal("12339")
    assert grade(*trial)["outcome"] == "wrong number"
    table.value = None
    attempt.answers.clear()
    score = grade(*trial)
    assert score["outcome"] == "stuck"
    assert score["not_shown"] == ["Ethanol concentration"]


def test_timed_answer_needs_the_selected_row(trial):
    truth, attempt, _, _ = trial
    truth.answers[0].time = 24
    attempt.answers[0].time = 24
    table = attempt.screens[0].table
    assert table
    table.time = 12
    assert grade(*trial, duration=36)["outcome"] == "wrong number"
    table.time = 24
    assert grade(*trial, duration=36)["outcome"] == "finished"


def test_calculation_requires_its_input_and_full_precision_answer(trial):
    truth, attempt, _, _ = trial
    truth.answers = [
        Answer(
            vessel="V02",
            metric="Twice",
            unit="g/L",
            value=62.508,
            tolerance=0.001,
            calculation="Double the final reading",
            inputs=["Ethanol"],
        )
    ]
    attempt.answers = [
        Submission(vessel="V02", metric="Twice", unit="g/L", value=Decimal("62.508"))
    ]
    assert grade(*trial)["outcome"] == "finished"
    attempt.answers[0].value = Decimal("62.50")
    assert grade(*trial)["outcome"] == "wrong number"
    attempt.answers[0].value = Decimal("62.508")
    attempt.screens.clear()
    assert grade(*trial)["outcome"] == "stuck"


def test_the_correct_result_can_be_a_question(trial):
    truth, attempt, _, _ = trial
    truth.answers.clear()
    truth.questions = ["Which flask?"]
    attempt.answers.clear()
    attempt.stuck = "Waiting for a reply"
    assert grade(*trial)["outcome"] == "finished"
    attempt.questions = ["Which run?"]
    assert grade(*trial)["outcome"] == "stuck"


def test_omissions_cover_ranges_and_named_sheet_notices(trial):
    truth, attempt, checks, _ = trial
    truth.left_out = [
        Omission(file="data.csv", at=at, reason="comment") for at in ("9:11", "Notes!F2", "Notes!G")
    ]
    checks["data.csv"].unread = ["9", "10", "11"]
    attempt.screens[0].text = "data.csv\nSkipped Notes!F2\nColumn Other!G not read"
    assert grade(*trial)["outcome"] == "stuck"
    attempt.screens[0].text += "\nColumn Notes!G not read"
    assert grade(*trial)["outcome"] == "finished"
