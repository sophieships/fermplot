"""Recover a selected interaction after two missing Plackett–Burman responses."""

import pytest
from sqlalchemy.orm import Session

from app.models.domain import AssayResult
from scripts.effects_reference.designs import plackett_burman
from tests.analysis_plan_fixtures import (
    add_other_response,
    set_retained_peak,
    set_retained_quality,
)
from tests.analysis_plan_fixtures import study as study
from tests.planning_fixtures import _planner_experiment, _planner_request
from tests.response_fixtures import _versions
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_effects_artifact_api import _invalidate
from tests.test_study_effects_censoring_api import _prepare_response

pytestmark = [pytest.mark.integration, pytest.mark.reference]


def _lose_value(db, run_id):
    set_retained_quality(db, run_id, "bad")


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


def _repair(study, **changes):
    body = _planner_request(
        study.client,
        study.experiment_id,
        response_id=_versions(study.client, study.experiment_id)["Peak"]["id"],
        count=1,
        capacity=12,
    )
    return study.client.post(study.root + "/design-proposals/preview", json={**body, **changes})


@pytest.mark.parametrize("study", [("raw", "descriptive", "seeded")], indirect=True)
def test_missing_replicate_is_repaired_even_when_its_setting_has_a_value(study):
    with Session(study.engine) as db, db.begin():
        _lose_value(db, study.run_ids[0])
    _invalidate(study, study.run_ids[0])
    study.refresh(study.run_ids[:1])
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


def test_repair_respects_censoring_that_can_change_the_maximum(study, scalar_fixture):
    _, (censored,) = _prepare_response(study, scalar_fixture, "max:v1", ((1.0, "left"),), 3.0)
    harmless = _repair(study)
    assert harmless.status_code == 200, harmless.text
    assert harmless.json()["contributing_count"] == 4

    with Session(study.engine) as db, db.begin():
        db.get_one(AssayResult, censored).censoring = "right"
    _invalidate(study, study.run_ids[0])
    study.refresh(study.run_ids[:1])
    result = _repair(study)
    assert result.status_code == 422, result.text
    assert "censored" in result.json()["detail"]["message"].lower()


@pytest.mark.parametrize("study", ["log"], indirect=True)
def test_log_response_identifies_its_scale_and_refuses_zero(study):
    study.refresh(study.run_ids)
    result = _repair(study)
    assert result.status_code == 200, result.text
    assert result.json()["response_scale"] == "log"
    assert any("natural-log" in note for note in result.json()["warnings"])

    with Session(study.engine) as db, db.begin():
        for hours in (0, 1):
            set_retained_peak(db, study.run_ids[0], 0, hours=hours)
    _invalidate(study, study.run_ids[0])
    study.refresh(study.run_ids[:1])
    refused = _repair(study)
    assert refused.status_code == 422, refused.text
    assert "positive" in refused.json()["detail"]["message"]
