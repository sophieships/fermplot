"""Recover a selected interaction after two missing Plackett–Burman responses."""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import Measurement, MeasurementNormalized
from scripts.effects_reference.designs import plackett_burman
from tests.analysis_plan_fixtures import add_other_response, set_retained_peak
from tests.analysis_plan_fixtures import study as study
from tests.channel_eligibility_fixtures import rewrite_run_channels
from tests.planning_fixtures import _planner_experiment, _planner_request
from tests.response_fixtures import _versions
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_effects_artifact_api import _invalidate
from tests.test_study_effects_censoring_api import _prepare_response

pytestmark = [pytest.mark.integration, pytest.mark.reference]


def _lose_value(db, run_id):
    for reading in db.scalars(select(Measurement).where(Measurement.run_id == run_id)):
        reading.quality = "bad"
        db.get_one(MeasurementNormalized, reading.normalized_measurement_id).quality = "bad"
    rewrite_run_channels(db, run_id)


def _screen(study):
    client = study.client
    axes = client.get(study.root + "/factors").json()["factors"]
    changes = [{"id": axis["id"], "name": f"X{i}"} for i, axis in enumerate(axes, 1)]
    changes.extend(
        {"position": i, "name": f"X{i}", "kind": "numeric", "dimensionless": True} for i in (7, 8)
    )
    study.write("PUT", "/factors", {"factors": changes})
    factors = client.get(study.root + "/factors").json()["factors"]
    units = client.get(study.root + "/design-units").json()["units"]
    design = plackett_burman(12)[:, :8]
    assignments = [
        {
            "unit_id": unit["id"],
            "factor_id": axis["id"],
            "kind": "planned",
            "value_numeric": "10" if sign > 0 else "2",
        }
        for unit, row in zip(units, design, strict=True)
        for axis, sign in zip(factors, row, strict=True)
    ]
    study.write("PUT", "/conditions", {"assignments": assignments})
    with Session(study.engine) as db, db.begin():
        for i, (run_id, row) in enumerate(zip(study.run_ids, design, strict=True), 1):
            if i in (4, 11):
                _lose_value(db, run_id)
            else:
                set_retained_peak(db, run_id, 5 + int(row[1] * row[2]))
    study.refresh(study.run_ids)
    return [units[3]["id"], units[10]["id"]], [factors[1]["id"], factors[2]["id"]]


@pytest.mark.parametrize("study", ["c12"], indirect=True)
def test_repair_and_followup_for_a_selected_interaction(study):
    missing, pair = _screen(study)
    before = study.effects()
    client, experiment = study.client, study.experiment_id
    path = study.root + "/design-proposals"
    request = _planner_request(
        client,
        experiment,
        count=2,
        capacity=20,
        response_id=before["response_id"],
        block_label="Follow-up",
        model="two_factor_interactions",
        interaction_factor_ids=pair,
        term=pair,
        effect=1,
    )

    short = client.post(path + "/preview", json=request)
    assert short.status_code == 200, short.text
    preview = short.json()
    assert (preview["existing_count"], preview["contributing_count"]) == (12, 10)
    assert preview["missing_unit_ids"] == missing
    assert (preview["baseline"]["rank"], preview["baseline"]["columns"]) == (9, 10)
    assert not preview["baseline"]["estimable"]
    assert preview["baseline"]["worst_loss_estimable"] is None
    assert preview["baseline"]["center_prediction_se"] is None
    assert len(preview["missing_settings"]) == 2
    assert preview["remaining_capacity"] == 4
    two = {item["key"]: item["metrics"] for item in preview["proposals"]}
    for key in ("repair", "repeats"):
        assert (two[key]["rank"], two[key]["columns"], two[key]["residual_df"]) == (11, 11, 1)
        assert not two[key]["worst_loss_estimable"]
    assert two["repair"]["power"] == pytest.approx(0.079905024)
    assert two["repeats"]["power"] == pytest.approx(0.119052983)

    request["count"] = 6
    long = client.post(path + "/preview", json=request)
    assert long.status_code == 200, long.text
    six = {item["key"]: item for item in long.json()["proposals"]}
    for key in ("targeted", "repeats", "foldover"):
        assert six[key]["metrics"]["residual_df"] == 5
        assert six[key]["alternative_phase"]["residual_df"] == 6
        assert six[key]["efficiency"]["fixed_count"] == 10
        assert six[key]["efficiency"]["added_count"] == 6
    assert six["repeats"]["metrics"]["power"] == pytest.approx(0.477617974)
    assert six["targeted"]["metrics"]["power"] == pytest.approx(0.87308, abs=1e-5)
    assert six["foldover"]["metrics"]["power"] == pytest.approx(0.844215, abs=1e-5)
    assert six["foldover"]["metrics"]["worst_loss_power"] == pytest.approx(0.665545, abs=1e-5)
    assert six["targeted"]["metrics"]["worst_loss_full_rank"]
    assert six["targeted"]["metrics"]["worst_loss_power"] == pytest.approx(0.73886, abs=1e-5)
    assert six["targeted"]["metrics"]["max_vif"] < 1.6


def _repair(study, **changes):
    body = _planner_request(
        study.client,
        study.experiment_id,
        response_id=_versions(study.client, study.experiment_id)["Peak"]["id"],
        count=1,
        capacity=12,
    )
    return study.client.post(study.root + "/design-proposals/preview", json={**body, **changes})


def test_missing_replicate_is_repaired_even_when_its_setting_has_a_value(study):
    with Session(study.engine) as db, db.begin():
        _lose_value(db, study.run_ids[0])
    study.refresh(study.run_ids)
    result = _repair(study)
    assert result.status_code == 200, result.text
    preview = result.json()
    units = study.client.get(study.root + "/design-units").json()["units"]
    assert preview["missing_unit_ids"] == [units[0]["id"]]
    assert preview["missing_settings"] == []
    assert preview["pending_unit_ids"] == []
    repair = next(p for p in preview["proposals"] if p["key"] == "repair")
    assert list(repair["runs"][0]["settings"].values()) == ["2"]
    assert repair["metrics"]["residual_df"] == 2
    assert repair["metrics"]["worst_loss_power"] == preview["baseline"]["power"]


@pytest.mark.parametrize("study", ["quadratic"], indirect=True)
def test_repair_distinguishes_lost_center_and_treatment_at_the_same_setting(study):
    units = study.client.get(study.root + "/design-units").json()["units"]
    factor = _planner_request(study.client, study.experiment_id)["term"][0]
    midpoint = {"unit_id": units[3]["id"], "factor_id": factor, "kind": "planned"}
    study.write("PUT", "/conditions", {"assignments": [{**midpoint, "value_numeric": "6"}]})
    with Session(study.engine) as db, db.begin():
        for run_id in study.run_ids[2:]:
            _lose_value(db, run_id)
    study.refresh(study.run_ids)
    response = _repair(study, count=3, centers=2)
    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["missing_unit_ids"] == [units[2]["id"], units[3]["id"]]
    repair = next(p for p in preview["proposals"] if p["key"] == "repair")
    assert sorted((r["settings"][factor], r["center"]) for r in repair["runs"]) == [
        ("6", False),
        ("6", True),
        ("6", True),
    ]
    assert repair["efficiency"]["fixed_count"] == 4
    assert repair["efficiency"]["added_count"] == 1


def test_repair_requires_current_results_only_for_selected_model_runs(study):
    response = _repair(study)
    assert response.status_code == 422
    assert "uncomputed" in response.json()["detail"]["message"]
    units = study.client.get(study.root + "/design-units").json()["units"]
    study.write(
        "PUT", "/design-units", {"units": [{"id": units[0]["id"], "design_role": "validation"}]}
    )
    add_other_response(study, study.experiment_id, primary=False)
    study.refresh(study.run_ids[1:])
    result = _repair(study)
    assert result.status_code == 200, result.text
    preview = result.json()
    assert (preview["existing_count"], preview["contributing_count"]) == (4, 3)
    assert preview["missing_unit_ids"] == []
    assert preview["baseline"]["residual_df"] == 1
    _invalidate(study, study.run_ids[2])
    stale = _repair(study)
    assert stale.status_code == 422
    assert "stale" in stale.json()["detail"]["message"]
    study.refresh([study.run_ids[2]])
    refreshed = _repair(study).json()
    assert refreshed["digest"] != preview["digest"]
    assert refreshed["proposals"] == preview["proposals"]


def test_foreign_and_retired_response_are_invisible(study):
    foreign = _planner_experiment(study.client)
    elsewhere = add_other_response(study, foreign, primary=True)
    retired = add_other_response(study, study.experiment_id, primary=False)
    study.write("PUT", "/responses", {"responses": [{"id": retired, "retire": True}]})
    for response in (elsewhere, retired):
        result = _repair(study, response_id=response)
        assert result.status_code == 404
        assert result.json() == {"detail": {"code": "not_found"}}


@pytest.mark.parametrize(("direction", "code"), [("right", 422), ("left", 200)])
def test_repair_respects_censoring_that_can_change_the_maximum(
    study, scalar_fixture, direction, code
):
    _prepare_response(study, scalar_fixture, "max:v1", ((1.0, direction),), 3.0)
    result = _repair(study)
    assert result.status_code == code, result.text
    if code == 422:
        assert "censored" in result.json()["detail"]["message"].lower()
    else:
        assert result.json()["contributing_count"] == 4


@pytest.mark.parametrize("study", ["log"], indirect=True)
def test_log_response_identifies_the_scale_of_the_planning_inputs(study):
    study.refresh(study.run_ids)
    result = _repair(study)
    assert result.status_code == 200, result.text
    assert result.json()["response_scale"] == "log"
    assert any("natural-log" in note for note in result.json()["warnings"])


@pytest.mark.parametrize(("study", "code"), [("raw", 200), ("log", 422)], indirect=["study"])
def test_zero_is_an_observation_only_on_the_raw_scale(study, code):
    with Session(study.engine) as db, db.begin():
        for reading in db.scalars(
            select(Measurement).where(
                Measurement.run_id == study.run_ids[0], Measurement.time_hours < 2
            )
        ):
            reading.value_numeric = 0
            db.get_one(MeasurementNormalized, reading.normalized_measurement_id).value_numeric = 0
        rewrite_run_channels(db, study.run_ids[0])
    study.refresh(study.run_ids)
    result = _repair(study)
    assert result.status_code == code, result.text
    if code == 422:
        assert "positive" in result.json()["detail"]["message"]
    else:
        assert result.json()["contributing_count"] == 4
