"""Availability of the observed response for one committed prediction."""

from dataclasses import replace

import pytest
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType, Run
from tests.analysis_plan_fixtures import refresh_effects_values
from tests.analysis_plan_fixtures import study as study
from tests.planning_fixtures import _destination_upload
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.scientific_regression.edge_fixtures import create_reporting_limit_assays
from tests.test_analysis_plan_limits_api import _response_id, _save
from tests.test_effects_artifact_api import _invalidate
from tests.test_experiment_confirmations import (
    NOISY,
    _bind,
    _commit,
    _draft,
    _history,
    _publish,
    _review,
)
from tests.test_study_effects_censoring_api import _prepare_response

pytestmark = pytest.mark.integration


def _declare_limit(study, **bounds):
    saved = _save(study, {"response_id": _response_id(study), **bounds})
    assert saved.status_code == 200, saved.text


@pytest.mark.reference
def test_inside_interval_but_below_original_minimum_after_plan_change(study, scalar_fixture):
    _declare_limit(study, lower=27)
    refresh_effects_values(study, [29.26776018, 30.29750382] * 2)
    original, body, headers = _review(study, Dose="6")
    assert original["prediction"]["prediction"] == pytest.approx([26.279912, 33.285352], abs=1e-6)
    assert original["limit"]["lower"] == 27
    assert original["limit"]["verdict"] == "pass"
    item = _commit(study, body, headers)
    assert item["meets_original_limit"] is None
    run = _draft(study)
    _bind(study, item["unit_id"], run)
    _declare_limit(study, lower=26)
    _publish(study, scalar_fixture.root, run, 26.468657)

    [live] = study.effects()["fit"]["confirmations"]
    assert live["runs"][0]["limits"][0]["verdict"] == "pass"
    [check] = _history(study)
    assert check["original"] == original
    assert check["observed"] == 26.468657
    assert check["inside"] is True
    assert check["meets_original_limit"] is False

    _invalidate(study, run)
    [stale] = _history(study)
    assert stale["reason"] == "result_not_current"
    assert stale["inside"] is stale["meets_original_limit"] is None


@pytest.mark.reference
@pytest.mark.parametrize("study", [replace(NOISY, variant="log")], indirect=True)
def test_a_log_response_meets_its_original_limit_in_reporting_units(study, scalar_fixture):
    _declare_limit(study, lower=2, upper=3)
    _, body, headers = _review(study, Dose="6")
    item = _commit(study, body, headers)
    run = _draft(study)
    _bind(study, item["unit_id"], run)
    # exp(log(3)) is just above 3, so a value that went through the log scale fails here.
    _publish(study, scalar_fixture.root, run, 3)

    [check] = _history(study)
    assert (check["observed"], check["meets_original_limit"]) == (3, True)


def test_retired_response_closes_the_check_and_preserves_the_prediction(
    study, monkeypatch, tmp_path
):
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    _declare_limit(study, lower=3)
    refresh_effects_values(study, NOISY.values)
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
    assert check["inside"] is check["observed"] is check["meets_original_limit"] is None


@pytest.mark.parametrize(
    ("assays", "reason", "live_reason"),
    [
        ([], "no_numeric_result", "no_current_values"),
        ([(3, "left"), (2, None)], "censored_result", "censored_result"),
        ([(3, "left"), (3, None)], None, None),
    ],
)
def test_saved_and_live_comparisons_require_a_resolved_assay_result(
    study, scalar_fixture, assays, reason, live_reason
):
    _prepare_response(
        study, scalar_fixture, "max:v1", ((1.0, "left"),), 3.0, censored_quality="suspect"
    )
    _declare_limit(study, lower=3)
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
    [group] = study.effects()["fit"]["confirmations"]
    [observed] = group["runs"]
    assert (check["reason"], group["reason"]) == (reason, live_reason)
    assert check["observed"] == group["mean"] == observed["value"]
    assert check["inside"] is group["inside"]
    if reason is None:
        assert check["status"] == "compared"
        assert check["observed"] == 3
        assert check["inside"] is not None
        assert check["meets_original_limit"] is True
        assert observed["limits"][0]["verdict"] == "pass"
    else:
        assert check["status"] == "unavailable"
        assert check["inside"] is check["observed"] is check["meets_original_limit"] is None
        assert observed["limits"][0]["verdict"] == "unknown"


@pytest.mark.parametrize("study", [NOISY], indirect=True)
def test_a_withdrawn_run_closes_the_check_and_refuses_an_upload(study, monkeypatch, tmp_path):
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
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
    result = _destination_upload(study.client, str(study.experiment_id), unit_id)
    assert result.status_code == 409, result.text
    assert result.json()["detail"]["code"] == "confirmation_already_bound"
    assert _history(study)[0]["reason"] == "binding_closed"


@pytest.mark.parametrize("study", [replace(NOISY, variant="mixed")], indirect=True)
def test_removed_label_prevents_committing_the_old_prediction(study):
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
