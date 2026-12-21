"""Mixed quadratic run sheets through measurement, prediction and prospective validation."""

from itertools import product
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType
from app.services.pilot_catalogue_plans import register_pilot_plan
from tests.analysis_plan_fixtures import set_retained_peak
from tests.balance_response_fixtures import _compute, _define
from tests.planning_fixtures import (
    _binding_command,
    _destination_upload,
    _mixed_preview,
    _planner_preview,
)
from tests.retained_balance_fixtures import _ingested
from tests.retained_execution_fixtures import attach_retained_source, retained_run
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_analysis_plans_api import _read, _revise
from tests.test_design_planner_repair_api import _lose_value
from tests.test_experiment_confirmations import _commit, _history, _review
from tests.test_study_effects_prediction_api import _effects, _prediction

pytestmark = [pytest.mark.integration, pytest.mark.reference]


def _peak(x, y, label):
    intercept, a, b = {"01": (32, 2, -3), "1": (48, -4, 5), "10": (40, 6, 2)}[label]
    mean = intercept + a * x + b * y + 4 * x * y - 2 * x**2 - 3 * y**2
    # This perturbation is orthogonal to every model column on the complete crossing.
    return mean + x * (3 * y**2 - 2) / 2


@pytest.fixture
def mixed_sheet(api_client, scalar_fixture, guarded_database):
    client = api_client(principal=scalar_fixture.actor)
    with Session(scalar_fixture.engine) as db, db.begin():
        register_pilot_plan(db, plan=scalar_fixture.plan, operator="test-effects", activate=True)
    experiment, request = _mixed_preview(client, ("X", "Y"))
    study = SimpleNamespace(
        client=client,
        experiment=experiment,
        root=f"/api/experiments/{experiment}",
        fixture=scalar_fixture,
        database_url=guarded_database.database_url,
    )
    spec = scalar_fixture.spec.model_dump(mode="json")
    spec["calculation"]["method"] = "max:v1"
    study.responses = _define(study, Peak=spec)
    request["factors"][1].update(low="20", high="24")
    request.update(model="full_quadratic", count=27, centers=3, capacity=28, reserve=1, seed=17)
    path, headers, body, sheet = _planner_preview(
        client, experiment, request, key="crossed_face_centered_ccd"
    )
    saved = client.post(path, json=body, headers=headers)
    assert saved.status_code == 200, saved.text
    [record] = client.get(study.root + "/design-proposals/history").json()["designs"]
    study.plan = _read(client, experiment)["current"]
    assert study.plan["id"] == record["revision_id"]
    x, y = [axis["factor_id"] for axis in request["factors"]]
    label = request["categorical"]["factor_id"]
    document = study.plan["document"]
    assert document["effects_model"] == "full_quadratic"
    assert {c["factor_id"]: c["coding"] for c in document["factor_codings"]} == {
        x: "number",
        y: "number",
        label: "categories",
    }
    study.points = {}
    for unit, row in zip(record["added_unit_ids"], sheet["runs"], strict=True):
        settings = row["settings"]
        a, b = (int(settings[x]) - 6) / 4, (int(settings[y]) - 22) / 2
        study.points[a, b, settings[label]] = unit
    assert set(study.points) == set(product((-1, 0, 1), (-1, 0, 1), ("01", "1", "10")))
    study.mixed = sheet["mixed"]
    study.peaks = {unit: _peak(*point) for point, unit in study.points.items()}
    return study


def _execute_peaks(study, peaks):
    fixture = study.fixture
    bindings = []
    with Session(fixture.engine) as db, db.begin():
        metric = db.get_one(MeasurementType, fixture.spec.input.metric_id)
        for unit, value in peaks.items():
            run = retained_run(db, metric, name=f"Flask {len(bindings) + 1}")
            attach_retained_source(db, run, fixture.root, quota=False)
            if value is None:
                _lose_value(db, run.id)
            else:
                set_retained_peak(db, run.id, value)
            bindings.append({"unit_id": unit, "run_id": str(run.id)})
    bound = _binding_command(study.client, study.experiment, {"bindings": bindings})
    assert bound.status_code == 200, bound.text
    _compute(study, study.responses, *(row["run_id"] for row in bindings))
    return _effects(study)


def test_mixed_quadratic_confirmation_keeps_the_reviewed_interval_and_training_fit(
    mixed_sheet, monkeypatch
):
    study = mixed_sheet
    effects = _execute_peaks(study, study.peaks)
    [response] = effects["responses"]
    assert response["outcome"] == "fitted", response["refusal"]
    fit = response["fit"]
    assert fit["model"] == "full_quadratic"
    assert fit["residual_df"] == study.mixed["intact"]["residual_df"] == 15
    assert fit["residual_sum_of_squares"] == pytest.approx(9)
    assert {
        tuple(t["factors"]): t["sum_of_squares"] for t in fit["terms"] if len(t["factors"]) == 2
    } == pytest.approx(
        {("X", "X"): 24, ("Y", "Y"): 54, ("X", "Y"): 192, ("X", "Label"): 304, ("Y", "Label"): 196}
    )
    assert {u["unit_id"]: u["response"] for u in fit["units"]} == study.peaks
    assert {tuple(p["coded"]): p["unit_id"] for p in fit["design_points"]} == study.points
    assert {tuple(p["coded"]) for p in fit["design_points"] if p["center"]} == {
        (0, 0, "01"),
        (0, 0, "1"),
        (0, 0, "10"),
    }

    setting = {"X": "8", "Y": "21.5", "Label": "01"}
    for label, expected in (("1", 43.5625), ("10", 41.3125)):
        other = _prediction(study, effects, {**setting, "Label": label})
        assert other["prediction"]["estimate"] == pytest.approx(expected)
    reviewed, command, headers = _review(study, **setting)
    assert reviewed["inputs_digest"] == response["inputs_digest"]
    forecast = reviewed["prediction"]
    assert forecast["natural"] == setting
    assert forecast["coded"] == {"X": 0.5, "Y": -0.25, "Label": "01"}
    assert forecast["support"]["status"] == "untested"
    assert forecast["estimate"] == pytest.approx(32.5625)
    # R predict.lm with Label*(X+Y) + X:Y + I(X^2) + I(Y^2), interval="prediction".
    assert forecast["prediction"] == pytest.approx((30.7134619739174, 34.4115380260826), abs=1e-9)
    item = _commit(study, {**command, "position": 28}, headers)
    assert item["plan_revision_id"] == study.plan["id"]
    assert item["status"] == "awaiting_result" and item["run_id"] is None
    assert item["original"] == reviewed
    [pending] = _effects(study)["responses"]
    assert pending["outcome"] == "fitted", pending["refusal"]
    assert pending["exclusions"] == {}
    assert pending["fit"]["units"] == fit["units"]
    assert pending["fit"]["terms"] == fit["terms"]
    cells = study.client.get(
        study.root + "/conditions", params={"unit_id": item["unit_id"], "kind": "planned"}
    )
    assert cells.status_code == 200, cells.text
    assert {
        c["factor_version"]["name"]: (c["value_numeric"], c["value_categorical"])
        for c in cells.json()["assignments"]
    } == {"X": ("8", None), "Y": ("21.5", None), "Label": (None, "01")}

    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(study.fixture.root))
    upload = _destination_upload(
        study.client,
        study.experiment,
        item["unit_id"],
        content=b"Time (h),Glucose (g/L)\n0,1\n1,29.5\n",
    )
    assert upload.status_code == 202, upload.text
    _ingested(study, upload.json()["job_id"])
    [bound] = _history(study)
    assert bound["status"] == "awaiting_result" and bound["run_id"] is not None
    _compute(study, study.responses, bound["run_id"])
    [result] = _history(study)
    assert result["original"] == reviewed
    assert result["status"] == "compared"
    updated = _effects(study)
    [current] = updated["responses"]
    assert current["inputs_digest"] != response["inputs_digest"]
    assert current["exclusions"] == {"validation": 1}
    assert current["fit"]["units"] == fit["units"]
    assert current["fit"]["terms"] == fit["terms"]
    assert _prediction(study, updated, setting)["prediction"] == forecast
    [group] = current["fit"]["confirmations"]
    [observation] = group["runs"]
    assert observation["run_id"] == result["run_id"] == bound["run_id"]
    assert group["natural"] == setting
    assert group["prediction"]["interval"] == forecast["prediction"]
    assert group["mean"] == result["observed"] == 29.5
    assert group["inside"] is result["inside"] is False

    additive = {**study.plan["document"], "effects_model": "main_effects"}
    saved = _revise(study.client, study.experiment, additive, reason="Compare additive predictions")
    assert saved.status_code == 200, saved.text
    [live] = _effects(study)["responses"][0]["fit"]["confirmations"]
    assert live["prediction"]["estimate"] == pytest.approx(29)
    assert live["inside"] is True
    assert _history(study) == [result]


def test_unexecuted_mixed_corner_refuses_but_a_missing_reading_allows_extrapolation(mixed_sheet):
    study = mixed_sheet
    corner = study.points[1, 1, "01"]
    remaining = {unit: peak for unit, peak in study.peaks.items() if unit != corner}
    [pending] = _execute_peaks(study, remaining)["responses"]
    assert pending["refusal"]["reason"] == "empty_cell"
    assert pending["refusal"]["levels"] == ["10", "24", "01"]

    effects = _execute_peaks(study, {corner: None})
    [response] = effects["responses"]
    assert response["outcome"] == "fitted", response["refusal"]
    fit = response["fit"]
    [missing] = fit["left_out"]
    assert (missing["unit_id"], missing["reason"]) == (corner, "missing_response")
    point = {"X": "10", "Y": "24", "Label": "01"}
    settings = {effects["factor_ids"][name]: value for name, value in point.items()}
    loss = next(row for row in study.mixed["losses"] if row["settings"] == settings)
    assert fit["residual_df"] == loss["one_run"]["residual_df"] == 14
    lost = _prediction(study, effects, point)["prediction"]
    assert (
        lost["support"]["status"] == loss["support_after_all_runs_lost"] == "hidden_extrapolation"
    )
    # R predict.lm for the same model refitted without the (10, 24, "01") corner.
    assert lost["estimate"] == pytest.approx(29.3510638297872, abs=1e-9)
    other = _prediction(study, effects, {**point, "Label": "1"})["prediction"]
    assert other["support"]["status"] == "tested"
