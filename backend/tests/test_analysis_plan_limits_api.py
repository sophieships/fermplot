"""Response limit declarations through the analysis plan command and revision reads."""

from uuid import uuid4

import pytest
from sqlalchemy import text

from tests.analysis_plan_fixtures import add_other_response
from tests.analysis_plan_fixtures import study as study
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_analysis_plans_api import (
    EMPTY,
    _foreign_experiment,
    _new_experiment,
    _read,
    _revise,
)

pytestmark = pytest.mark.integration


def _current(study):
    return _read(study.client, study.experiment_id)["current"]


def _response_id(study):
    return _read(study.client, study.experiment_id)["equivalence_responses"][0]["id"]


def _save(study, *limits):
    return _revise(study.client, study.experiment_id, {**EMPTY, "response_limits": list(limits)})


def test_limits_round_trip_in_response_order_and_reordering_is_a_noop(study):
    peak = _response_id(study)
    other = add_other_response(study, study.experiment_id, primary=False)
    rows = sorted(
        [{"response_id": peak, "lower": -2.5}, {"response_id": other, "upper": 8.0}],
        key=lambda item: item["response_id"],
    )
    saved = _save(study, *reversed(rows))
    assert saved.status_code == 200, saved.text
    current = _current(study)
    assert [item["response_id"] for item in current["document"]["response_limits"]] == sorted(
        [peak, other]
    )
    by_response = {item["response_id"]: item for item in current["document"]["response_limits"]}
    assert by_response[peak] == {"response_id": peak, "lower": -2.5}
    assert by_response[other] == {"response_id": other, "upper": 8.0}
    assert _save(study, *rows).status_code == 200
    assert _current(study)["revision"] == current["revision"]


def test_empty_limits_keep_the_original_plan_digest(study):
    before = _current(study)
    assert before["document_digest"] == (
        "a9d5f6d002d956b8af5787a05e0ca000d45c03977ffa54ee8fbed719fed5fd23"
    )
    saved = _save(study)
    assert saved.status_code == 200, saved.text
    after = _current(study)
    assert after["revision"] == 1
    assert after["document"] == {"schema_version": 1}
    assert after["document_digest"] == before["document_digest"]


@pytest.mark.parametrize(
    ("study", "bounds", "reason"),
    [
        ("raw", [{}], "at least one bound"),
        ("raw", [{"lower": 3, "upper": 3}], "below the upper bound"),
        ("raw", [{"lower": 4, "upper": 3}], "below the upper bound"),
        ("log", [{"upper": 0}], "positive for a log-scale response"),
        ("raw", [{"lower": 1}, {"upper": 2}], "once per response"),
    ],
    indirect=["study"],
)
def test_invalid_limits_name_the_response_and_reason(study, bounds, reason):
    identity = _response_id(study)
    refused = _save(study, *({"response_id": identity, **bound} for bound in bounds))
    assert refused.status_code == 422, refused.text
    detail = refused.json()["detail"]
    assert detail["response_id"] == identity
    assert reason in detail["message"]


def test_limits_refuse_responses_outside_the_experiment_and_workspace(study):
    experiment = _new_experiment(study.client)
    same_workspace = add_other_response(study, experiment, primary=True)
    other_workspace_experiment = _foreign_experiment(study.engine)
    other_workspace = uuid4()
    with study.engine.begin() as connection:
        connection.execute(
            text("""
                INSERT INTO experiment_response_definitions
                    (id, workspace_id, experiment_id, label, position, is_primary, objective)
                SELECT :response, workspace_id, id, 'Foreign response', 1, true, 'descriptive'
                FROM experiments WHERE id = :experiment
            """),
            {"response": other_workspace, "experiment": other_workspace_experiment},
        )
    for identity in (same_workspace, str(other_workspace)):
        refused = _save(study, {"response_id": identity, "lower": 2})
        assert refused.status_code == 404, refused.text
        assert refused.json()["detail"] == {"code": "not_found"}


def test_only_the_changed_limits_response_gets_evidence_and_a_capture(study):
    peak = _response_id(study)
    other = add_other_response(study, study.experiment_id, primary=False)
    saved = _save(study, {"response_id": peak, "upper": 6}, {"response_id": other, "lower": 2})
    assert saved.status_code == 200, saved.text
    assert not _current(study)["after_results"]
    study.refresh(study.run_ids)
    study.refresh(study.run_ids, "Other response")

    saved = _save(study, {"response_id": peak, "upper": 7}, {"response_id": other, "lower": 2})
    assert saved.status_code == 200, saved.text
    current = _current(study)
    assert current["after_results"]
    assert {key: item["result_count"] for key, item in current["results_evidence"].items()} == {
        peak: 4
    }
    assert set(current["effects_captures"]) == {peak}
    [change] = current["changed_fields"]
    assert change["path"] == "/document/response_limits"
    assert next(item["upper"] for item in change["before"] if item["response_id"] == peak) == 6
    assert next(item["upper"] for item in change["after"] if item["response_id"] == peak) == 7
