"""Response limit declarations through the analysis plan command and revision reads."""

from uuid import uuid4

import pytest
from sqlalchemy import text

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from tests.analysis_plan_fixtures import add_other_response
from tests.analysis_plan_fixtures import study as study
from tests.migration_fixtures import _refused
from tests.response_fixtures import _put_responses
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
    return _read(study.client, study.experiment_id)["response_options"][0]["id"]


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


@pytest.mark.parametrize("study", ["log"], indirect=True)
def test_invalid_limits_name_the_response_and_reason(study):
    identity = _response_id(study)
    for bounds, reason in (
        ([{}], "at least one bound"),
        ([{"lower": 3, "upper": 3}], "below the upper bound"),
        ([{"upper": 0}], "positive for a log-scale response"),
        ([{"lower": 1}, {"upper": 2}], "once per response"),
    ):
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


def test_limit_rows_are_scoped_validated_and_sealed(study):
    response = _response_id(study)
    foreign = add_other_response(study, _new_experiment(study.client), primary=True)
    table = "experiment_analysis_plan_response_limits"
    insert = f"""
        INSERT INTO {table}
            (plan_revision_id, response_id, experiment_id, workspace_id, analysis_scale,
             lower, upper, after_results)
        VALUES (:revision, :response, :experiment, :workspace, :scale, :lower, :upper, false)
    """
    scope = {
        "revision": uuid4(),
        "response": response,
        "experiment": study.experiment_id,
        "workspace": DEVELOPMENT_SANDBOX_ID,
        "scale": "raw",
        "lower": 1.0,
        "upper": None,
    }
    for change in ({"response": foreign}, {"scale": "log"}):
        assert _refused(study.engine, insert, {**scope, **change}) == (
            "23503",
            "fk_analysis_plan_limit_response",
        )
    for change in (
        {"lower": None},
        {"lower": float("nan")},
        {"lower": None, "upper": float("inf")},
        {"upper": 0.5},
    ):
        assert _refused(study.engine, insert, {**scope, **change}) == (
            "23514",
            "chk_analysis_plan_limit_bounds",
        )

    other = add_other_response(study, study.experiment_id, primary=False)
    saved = _save(study, {"response_id": response, "upper": 3})
    assert saved.status_code == 200, saved.text
    revision = _current(study)["id"]
    assert (
        _refused(study.engine, insert, {**scope, "revision": revision, "response": other})[0]
        == "23514"
    )
    for mutation in (f"UPDATE {table} SET upper = 8", f"DELETE FROM {table}"):
        assert (
            _refused(study.engine, mutation + " WHERE plan_revision_id = :id", {"id": revision})[0]
            == "23514"
        )


def test_only_the_changed_limits_response_gets_evidence_and_a_capture(study):
    peak = _response_id(study)
    other = add_other_response(study, study.experiment_id, primary=False)
    saved = _save(study, {"response_id": peak, "upper": 6}, {"response_id": other, "lower": 2})
    assert saved.status_code == 200, saved.text
    assert not _current(study)["after_results"]
    study.refresh(study.run_ids)

    saved = _save(study, {"response_id": peak, "upper": 6}, {"response_id": other, "lower": 1})
    assert saved.status_code == 200, saved.text
    assert not _current(study)["after_results"]
    saved = _save(study, {"response_id": peak, "upper": 7}, {"response_id": other, "lower": 1})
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


@pytest.mark.parametrize("field", ["response_limits", "equivalence_targets"])
def test_retired_response_declarations_can_only_be_carried_forward_or_removed(study, field):
    other = add_other_response(study, study.experiment_id, primary=False)
    if field == "response_limits":
        entry = {"response_id": other, "lower": 1}
        change = {"lower": 2}
    else:
        [factor] = study.client.get(study.root + "/factors").json()["factors"]
        entry = {
            "response_id": other,
            "factor_id": factor["id"],
            "level": "10",
            "reference_level": "2",
            "low": -1,
            "high": 1,
        }
        change = {"high": 2}

    def save(document):
        return _revise(study.client, study.experiment_id, {**EMPTY, **document})

    written = save({field: [entry]})
    assert written.status_code == 200, written.text
    retired = _put_responses(
        study.client, study.experiment_id, {"responses": [{"id": other, "retire": True}]}
    )
    assert retired.status_code == 200, retired.text
    plan = _read(study.client, study.experiment_id)
    assert next(item for item in plan["response_options"] if item["id"] == other) == {
        "id": other,
        "label": "Other response",
        "scale": "raw",
        "retired": True,
        "unit_symbol": "g/L",
    }
    same = save(plan["current"]["document"])
    assert same.status_code == 200, same.text
    assert _current(study)["revision"] == plan["current"]["revision"]

    unrelated = save({field: [entry], "primary_question": "best_condition"})
    assert unrelated.status_code == 200, unrelated.text
    revised = _current(study)
    assert revised["document"]["primary_question"] == "best_condition"
    assert revised["document"][field] == [entry]

    def assert_refused(declaration):
        refused = save({field: [declaration], "primary_question": "best_condition"})
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"] == {
            "code": "analysis_plan_retired_response_declaration",
            "response_id": other,
            "path": f"/document/{field}/0",
            "message": "Other response is retired. Keep or remove its existing declarations.",
        }

    assert_refused({**entry, **change})
    removed = save({"primary_question": "best_condition"})
    assert removed.status_code == 200, removed.text
    assert _current(study)["document"] == {
        "schema_version": 1,
        "primary_question": "best_condition",
    }
    assert_refused(entry)
