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
    check = Stored(status="read", expected=1, read=1, harvest=[point], runs={"V02": "second"})
    catalog = {"Ethanol": Metric(code="ethanol_conc", label="Ethanol concentration", unit="g/L")}
    return truth, attempt, {"data.csv": check}, catalog


def test_display_precision_does_not_relax_stored_tolerance(trial):
    assert grade(*trial)["outcome"] == "finished"
    check = trial[2]["data.csv"]
    check.harvest[0] = check.harvest[0].model_copy(update={"value": 31.251})
    assert grade(*trial)["outcome"] == "wrong number"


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
    imports["data.csv"].harvest[0] = (
        imports["data.csv"].harvest[0].model_copy(update={"value": 12345})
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
