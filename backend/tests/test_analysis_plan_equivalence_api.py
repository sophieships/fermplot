"""Equivalence declarations through the revision and Effects reads."""

from uuid import uuid4

import pytest

from app.core.digests import ARTIFACT_V1, canonical_digest
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from tests.analysis_plan_fixtures import study as study
from tests.migration_fixtures import _refused
from tests.planning_fixtures import _design_edit
from tests.response_fixtures import _put_responses, _versions
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_analysis_plans_api import EMPTY, FACTORS, _new_experiment, _read, _revise

pytestmark = pytest.mark.integration


def _target(study, response=None):
    [factor] = study.client.get(study.root + "/factors").json()["factors"]
    plan = _read(study.client, study.experiment_id)
    return {
        "response_id": response or plan["equivalence_responses"][0]["id"],
        "factor_id": factor["id"],
        "level": "10",
        "reference_level": "2",
        "low": -2.0,
        "high": 2.0,
    }


def _save(study, *targets, **fields):
    return _revise(
        study.client, study.experiment_id, {**EMPTY, **fields, "equivalence_targets": list(targets)}
    )


def _response(study, experiment, *, primary):
    spec = _versions(study.client, study.experiment_id)["Peak"]["active_spec"]["spec"]
    saved = _put_responses(
        study.client,
        experiment,
        {
            "responses": [
                {
                    "label": "Other response",
                    "position": 1 if primary else 2,
                    "is_primary": primary,
                    "spec": spec,
                }
            ]
        },
    )
    assert saved.status_code == 200, saved.text
    return _versions(study.client, experiment)["Other response"]["id"]


def test_targets_round_trip_in_history_and_fit_the_declared_reference(study):
    target = {**_target(study), "level": "2", "reference_level": "10"}
    saved = _save(study, target)
    assert saved.status_code == 200, saved.text
    plan = _read(study.client, study.experiment_id)["current"]
    document = {**EMPTY, "equivalence_targets": [target]}
    assert plan["document"] == document
    assert plan["document_digest"] == canonical_digest(document, ARTIFACT_V1)
    assert plan["changed_fields"] == [
        {"path": "/document/equivalence_targets", "before": None, "after": [target]}
    ]
    assert not plan["after_results"]
    study.refresh(study.run_ids)
    fit = study.effects()["fit"]
    [entry] = fit["equivalence"]
    [effect] = fit["effects"]
    result = entry["result"]
    assert result["estimate"] == pytest.approx(-effect["estimate"])
    assert result["interval_level"] == pytest.approx(0.90)
    assert -2 < result["low"] <= result["high"] < 2
    assert result["verdict"] == "equivalent" and not entry["after_results"]
    assert _save(study).status_code == 200
    history = _read(study.client, study.experiment_id, limit=1, offset=1)
    assert history["current"]["document"] == EMPTY
    assert history["revisions"] == [plan]


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"level": "8"}, "planned levels"),
        ({"level": "2"}, "must differ"),
        ({"low": 0.2}, "low < 0 < high"),
        ({"low": None, "high": None, "ratio_low": 0.8, "ratio_high": 1.25}, "difference bounds"),
        ({"ratio_low": 0.8, "ratio_high": 1.25}, "use only difference bounds"),
    ],
)
def test_invalid_targets_name_the_contrast_and_reason(study, change, reason):
    target = {**_target(study), **change}
    refused = _save(study, target)
    assert refused.status_code == 422, refused.text
    detail = refused.json()["detail"]
    assert detail["response_id"] == target["response_id"]
    assert detail["factor_id"] == target["factor_id"]
    assert detail["level"] == target["level"]
    assert detail["reference_level"] == "2"
    assert reason in detail["message"]


@pytest.mark.parametrize("study", ["log"], indirect=True)
def test_log_response_requires_a_ratio_margin_straddling_one(study):
    target = _target(study)
    wrong_form = _save(study, target)
    assert wrong_form.status_code == 422, wrong_form.text
    assert "use only ratio bounds" in wrong_form.json()["detail"]["message"]
    target = {**target, "low": None, "high": None, "ratio_low": 1.1, "ratio_high": 1.5}
    wrong_margin = _save(study, target)
    assert wrong_margin.status_code == 422, wrong_margin.text
    assert "0 < low < 1 < high" in wrong_margin.json()["detail"]["message"]
    valid = _save(study, {**target, "ratio_low": 0.75})
    assert valid.status_code == 200, valid.text


def test_targets_are_labeled_after_results_for_the_changed_response_only(study):
    target = _target(study)
    study.refresh(study.run_ids)
    other = _response(study, study.experiment_id, primary=False)
    other_target = {**target, "response_id": other}
    saved = _save(study, other_target)
    assert saved.status_code == 200, saved.text
    first = _read(study.client, study.experiment_id)["current"]
    assert not first["after_results"]
    assert not first["results_evidence"]

    saved = _save(study, target, other_target)
    assert saved.status_code == 200, saved.text
    revised = _read(study.client, study.experiment_id)["current"]
    assert revised["after_results"]
    assert revised["results_evidence"][target["response_id"]]["result_count"] == len(study.run_ids)
    assert other not in revised["results_evidence"]
    answered = study.client.get(
        study.root + "/effects", params={"response_ids": target["response_id"]}
    )
    [response] = answered.json()["responses"]
    [entry] = response["fit"]["equivalence"]
    assert entry["after_results"]

    saved = _save(study, {**target, "high": 3}, other_target)
    assert saved.status_code == 200, saved.text
    assert _read(study.client, study.experiment_id)["current"]["after_results"]


def test_targets_reject_foreign_identities_and_rows_cannot_be_rewritten(study):
    target = _target(study)
    foreign = _new_experiment(study.client)
    assert _design_edit(study.client, foreign, "factors", FACTORS).status_code == 200
    [factor] = study.client.get(f"/api/experiments/{foreign}/factors").json()["factors"]
    response = _response(study, foreign, primary=True)
    for change in ({"response_id": response}, {"factor_id": factor["id"]}):
        refused = _save(study, {**target, **change})
        assert refused.status_code == 404, refused.text
        assert refused.json()["detail"] == {"code": "not_found"}

    table = "experiment_analysis_plan_equivalence_targets"
    insert = f"""
        INSERT INTO {table}
            (plan_revision_id, response_id, factor_id, experiment_id, workspace_id,
             level, reference_level, analysis_scale, low, high, ratio_low, ratio_high, after_results)
        VALUES (:revision, :response_id, :factor_id, :experiment, :workspace,
                '10', '2', :scale, :low, :high, :ratio_low, :ratio_high, false)
    """
    scope = {
        **target,
        "experiment": study.experiment_id,
        "workspace": DEVELOPMENT_SANDBOX_ID,
        "revision": uuid4(),
        "scale": "raw",
        "ratio_low": None,
        "ratio_high": None,
    }
    for change in ({"response_id": response}, {"factor_id": factor["id"]}):
        assert _refused(study.engine, insert, {**scope, **change})[0] == "23503"
    assert _refused(study.engine, insert, {**scope, "scale": "log"})[0] == "23514"
    log_margin = {
        **scope,
        "scale": "log",
        "low": None,
        "high": None,
        "ratio_low": 0.8,
        "ratio_high": 1.25,
    }
    assert _refused(study.engine, insert, log_margin)[0] == "23503"
    assert _save(study, target).status_code == 200
    revision = _read(study.client, study.experiment_id)["current"]["id"]
    assert _refused(study.engine, insert, {**scope, "revision": revision})[0] == "23514"
    for mutation in (f"UPDATE {table} SET high = 8", f"DELETE FROM {table}"):
        assert (
            _refused(study.engine, mutation + " WHERE plan_revision_id = :id", {"id": revision})[0]
            == "23514"
        )


def test_a_multilevel_factor_requires_categorical_coding_for_a_target(study):
    target = _target(study)
    units = study.client.get(study.root + "/design-units").json()["units"]
    study.write(
        "PUT",
        "/conditions",
        {
            "assignments": [
                {
                    "unit_id": unit["id"],
                    "factor_id": target["factor_id"],
                    "kind": "planned",
                    "value_numeric": value,
                }
                for unit, value in zip(units, ("2", "6", "10", "10"), strict=True)
            ],
        },
    )
    coding = {"factor_id": target["factor_id"]}
    refused = _save(study, target, factor_codings=[{**coding, "coding": "number"}])
    assert refused.status_code == 422, refused.text
    assert "two non-center levels" in refused.json()["detail"]["message"]
    categorical = _save(study, target, factor_codings=[{**coding, "coding": "categories"}])
    assert categorical.status_code == 200, categorical.text


@pytest.mark.parametrize("study", ["quadratic-saturated"], indirect=True)
def test_a_refused_fit_returns_no_equivalence_verdict(study):
    saved = _save(study, _target(study), effects_model="full_quadratic")
    assert saved.status_code == 200, saved.text
    study.refresh(study.run_ids)
    result = study.effects()
    assert result["outcome"] == "refused"
    assert result["refusal"]["reason"] == "no_residual_degrees_of_freedom"
    assert result["fit"] is None
