"""Availability of the observed response for one committed prediction."""

import pytest
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType, Run
from tests.analysis_plan_fixtures import study as study
from tests.planning_fixtures import _destination_upload
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.scientific_regression.edge_fixtures import create_reporting_limit_assays
from tests.test_experiment_confirmations import _bind, _commit, _draft, _history, _review
from tests.test_study_effects_censoring_api import _prepare_response

pytestmark = pytest.mark.integration


def test_retired_response_closes_the_check_and_preserves_the_prediction(
    study, monkeypatch, tmp_path
):
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    study.refresh(study.run_ids)
    original, body, headers = _review(study, Dose="6")
    unit_id = _commit(study, body, headers)["unit_id"]
    study.write("PUT", "/responses", {"responses": [{"id": body["response_id"], "retire": True}]})
    read = study.client.get(study.root + "/design-units", params={"unit_id": unit_id})
    assert read.json()["units"][0]["confirmation_status"] == "closed"
    result = _destination_upload(study.client, str(study.experiment_id), unit_id)
    assert result.status_code == 409
    assert result.json()["detail"]["code"] == "confirmation_response_changed"
    [check] = _history(study)
    assert check["original"] == original
    assert check["status"] == "unavailable"
    assert check["reason"] == "response_retired"
    assert check["inside"] is check["observed"] is None


@pytest.mark.parametrize(
    ("assays", "reason"),
    [
        ([], "no_numeric_result"),
        ([(3, "left")], "censored_result"),
        ([(3, "left"), (2, None)], "censored_result"),
        ([(3, "left"), (3, None)], None),
    ],
)
def test_comparison_requires_an_exact_assay_peak(study, scalar_fixture, assays, reason):
    _prepare_response(study, scalar_fixture, "max:v1", ((1.0, "left"),), 3.0)
    _, body, headers = _review(study, Dose="6")
    item = _commit(study, body, headers)
    run_id = _draft(study)
    _bind(study, item["unit_id"], run_id)
    with Session(study.engine) as db, db.begin():
        run = db.get_one(Run, run_id)
        metric = db.get_one(MeasurementType, scalar_fixture.spec.input.metric_id)
        readings = [
            {"time_hours": hour, "value": value, "censoring": direction}
            for hour, (value, direction) in enumerate(assays)
        ]
        create_reporting_limit_assays(db, run, metric, None, readings)
        run.data_revision += 1
    study.refresh([run_id])
    [check] = _history(study)
    assert check["reason"] == reason
    if reason is None:
        assert check["status"] == "compared"
        assert check["observed"] == 3
    else:
        assert check["status"] == "unavailable"
        assert check["inside"] is check["observed"] is None


def test_a_closed_confirmation_refuses_a_destination_upload_before_queuing(
    study, monkeypatch, tmp_path
):
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    study.refresh(study.run_ids)
    _, body, headers = _review(study, Dose="6")
    unit_id = _commit(study, body, headers)["unit_id"]
    run = _draft(study)
    _bind(study, unit_id, run)
    study.write("POST", f"/runs/{run}/unassign", {"reason": "Withdraw"})
    result = _destination_upload(study.client, str(study.experiment_id), unit_id)
    assert result.status_code == 409, result.text
    assert result.json()["detail"]["code"] == "confirmation_already_bound"
    assert _history(study)[0]["reason"] == "binding_closed"


def test_planned_units_expose_the_binding_state_without_paging_history(study):
    study.refresh(study.run_ids)
    _, body, headers = _review(study, Dose="6")
    unit_id = _commit(study, body, headers)["unit_id"]

    def state():
        read = study.client.get(study.root + "/design-units", params={"unit_id": unit_id})
        assert read.status_code == 200, read.text
        [unit] = read.json()["units"]
        return unit["confirmation_status"]

    assert state() == "awaiting_run"
    run = _draft(study)
    _bind(study, unit_id, run)
    assert state() == "bound"
    study.write("POST", f"/runs/{run}/unassign", {"reason": "Withdraw"})
    assert state() == "closed"


@pytest.mark.parametrize("study", ["mixed"], indirect=True)
def test_removed_label_prevents_committing_the_old_prediction(study):
    study.refresh(study.run_ids)
    original, _, _ = _review(study, Dose="6", Feed="low:light")
    feed = original["confirmation"]["factor_values"][1]
    study.write(
        "PUT",
        "/factors",
        {"factors": [{"id": feed["factor_id"], "levels": ["high:light", "new"]}]},
    )
    review, _, _ = _review(study, Dose="6", Feed="low:light")
    assert review["prediction"]["estimate"] == original["prediction"]["estimate"]
    assert review["confirmation"] is None
    assert review["confirmation_reason"] == "undeclared_level"
