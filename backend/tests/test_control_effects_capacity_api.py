"""Control revisions retain each available prior result within the command budget."""

import pytest
from sqlalchemy import text

from app.db import transaction_budget
from app.services import prepared_study
from app.services.effects.retained import captures as effects_captures
from app.services.effects.retained import read as effects_read
from tests.analysis_plan_fixtures import refresh_effects_values
from tests.analysis_plan_fixtures import study as study
from tests.response_fixtures import _versions
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_effects_captures_api import (
    _add_responses,
    _assert_payload,
    _capture_path,
    _effects,
    _model_revision_request,
)

pytestmark = pytest.mark.integration


def _change_control(study):
    path = study.root + "/design-units"
    unit = study.client.get(path).json()["units"][0]
    body = {"units": [{"id": unit["id"], "sample_role": "control"}]}
    _, _, headers = _model_revision_request(study)
    return study.client.put(path, json=body, headers=headers)


@pytest.mark.parametrize("stage", ["load", "fit", "cohort"])
def test_control_revision_records_a_verified_capacity_refusal(study, monkeypatch, stage):
    study.refresh(study.run_ids)
    if stage == "cohort":
        monkeypatch.setitem(prepared_study.PLANNING_LIMITS, "home_runs", 3)
    else:
        module = prepared_study if stage == "load" else effects_read
        monkeypatch.setattr(module, "PREPARED_BYTES", 100)
    refusal = study.client.get(study.root + "/effects")
    code = "prepared_cohort_over_capacity" if stage == "cohort" else "prepared_payload_too_large"
    assert refusal.json()["detail"]["code"] == code
    answer = _change_control(study)
    assert answer.status_code == 200, answer.text
    history = study.client.get(study.root + "/analysis-plan")
    assert history.status_code == 200, history.text
    current = history.json()["current"]
    assert current["control"]["status"] == "identified"
    assert current["effects_captures"] == {}
    if stage == "load":
        assert history.json()["effects_model_suggestion"] is None
    [evidence] = current["results_evidence"].values()
    assert evidence["result_count"] == 4
    assert evidence["effects_refusal"] == code


@pytest.mark.parametrize("mixed", [False, True])
def test_one_locked_read_verifies_available_captures_and_oversized_responses(
    study, monkeypatch, mixed
):
    other = "Yield with a longer label"
    _add_responses(study, other)
    study.refresh(study.run_ids)
    study.refresh(study.run_ids, other)
    before = _effects(study)
    path = study.root + "/effects"
    sizes = {
        key: len(study.client.get(path, params={"response_ids": key}).content) for key in before
    }
    small, large = sorted(sizes, key=lambda key: sizes[key])
    assert sizes[small] < sizes[large]
    monkeypatch.setattr(effects_read, "PREPARED_BYTES", sizes[small if mixed else large])
    assert study.client.get(path).status_code == 413
    elapsed = 0
    load = effects_captures.load_effects_inputs

    def slow_locked_load(db, *args, **kwargs):
        nonlocal elapsed
        if db.scalar(text("SHOW transaction_read_only")) == "off":
            elapsed += 8
        return load(db, *args, **kwargs)

    monkeypatch.setattr(transaction_budget, "monotonic", lambda: elapsed)
    monkeypatch.setattr(effects_captures, "load_effects_inputs", slow_locked_load)
    answer = _change_control(study)
    assert answer.status_code == 200, answer.text
    current = study.client.get(study.root + "/analysis-plan").json()["current"]
    captures = current["effects_captures"]
    assert set(captures) == ({small} if mixed else set(before))
    if mixed:
        assert current["results_evidence"][large]["effects_refusal"] == "prepared_payload_too_large"
    for key, capture in captures.items():
        kept = study.client.get(_capture_path(study, capture))
        _assert_payload(kept.json()["response"], before[key])


def test_control_revision_splits_oversized_inputs_without_losing_results(study, monkeypatch):
    _add_responses(study, "Yield")
    study.refresh(study.run_ids)
    study.refresh(study.run_ids, "Yield")
    before = _effects(study)
    matrix = study.root + "/matrix"
    largest = max(
        len(study.client.get(matrix, params={"response_ids": key}).content) for key in before
    )
    combined = len(study.client.get(matrix).content)
    monkeypatch.setattr(prepared_study, "PREPARED_BYTES", (largest + combined) // 2)
    assert study.client.get(study.root + "/effects").status_code == 413
    answer = _change_control(study)
    assert answer.status_code == 200, answer.text
    current = study.client.get(study.root + "/analysis-plan").json()["current"]
    assert set(current["effects_captures"]) == set(before)
    for key, capture in current["effects_captures"].items():
        stored = study.client.get(_capture_path(study, capture))
        _assert_payload(stored.json()["response"], before[key])


@pytest.mark.parametrize("study", [("quadratic", "maximize")], indirect=True)
def test_individual_capture_checks_a_limit_on_another_response(study, monkeypatch):
    _add_responses(study, "Yield")
    other = _versions(study.client, study.experiment_id)["Yield"]["id"]
    study.write(
        "PUT",
        "/analysis-plan",
        {
            "document": {
                "schema_version": 1,
                "effects_model": "full_quadratic",
                "response_limits": [{"response_id": other, "upper": 5.8}],
            }
        },
    )
    refresh_effects_values(study, [4, 6, 5, 4])
    study.refresh(study.run_ids, "Yield")
    path = study.root + "/effects"
    joint = study.client.get(path)
    peak = _versions(study.client, study.experiment_id)["Peak"]["id"]
    single = study.client.get(path, params={"response_ids": peak})
    [expected] = single.json()["responses"]
    [candidate] = expected["fit"]["candidates"]
    assert candidate["limits"][0]["response_id"] == other
    monkeypatch.setattr(
        effects_read, "PREPARED_BYTES", (len(joint.content) + len(single.content)) // 2
    )
    assert study.client.get(path).status_code == 413
    answer = _change_control(study)
    assert answer.status_code == 200, answer.text
    current = study.client.get(study.root + "/analysis-plan").json()["current"]
    stored = study.client.get(_capture_path(study, current["effects_captures"][peak]))
    _assert_payload(stored.json()["response"], expected)


def test_control_revision_conflicts_if_a_response_retires_during_preparation(study, monkeypatch):
    _add_responses(study, "Yield")
    study.refresh(study.run_ids)
    study.refresh(study.run_ids, "Yield")
    other = _versions(study.client, study.experiment_id)["Yield"]["id"]
    fit = effects_captures.fit_effects
    retired = False

    def retire_during_fit(inputs):
        nonlocal retired
        if not retired:
            retired = True
            study.write("PUT", "/responses", {"responses": [{"id": other, "retire": True}]})
        return fit(inputs)

    monkeypatch.setattr(effects_read, "PREPARED_BYTES", 100)
    monkeypatch.setattr(effects_captures, "fit_effects", retire_during_fit)
    answer = _change_control(study)
    assert answer.status_code == 412, answer.text
    assert (
        study.client.get(study.root + "/design-units").json()["units"][0]["sample_role"]
        == "treatment"
    )


def test_control_change_aborts_if_oversized_fit_inputs_change(study, monkeypatch):
    study.refresh(study.run_ids)
    path = study.root + "/analysis-plan"
    before = study.client.get(path).json()
    load = effects_captures.load_effects_inputs

    def load_with_changed_label(db, *args, **kwargs):
        inputs = load(db, *args, **kwargs)
        if db.scalar(text("SHOW transaction_read_only")) == "off":
            inputs.study.responses[0] = inputs.study.responses[0].model_copy(
                update={"label": "Changed during preparation"}
            )
        return inputs

    monkeypatch.setattr(effects_read, "PREPARED_BYTES", 100)
    monkeypatch.setattr(effects_captures, "load_effects_inputs", load_with_changed_label)
    refused = _change_control(study)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "inputs_changed"
    assert study.client.get(path).json() == before


def test_control_change_aborts_if_a_refused_load_recovers_under_lock(study, monkeypatch):
    study.refresh(study.run_ids)
    path = study.root + "/analysis-plan"
    before = study.client.get(path).json()
    load = effects_captures.load_effects_inputs

    def refuse_snapshot(db, *args, **kwargs):
        if db.scalar(text("SHOW transaction_read_only")) == "on":
            with monkeypatch.context() as limited:
                limited.setattr(prepared_study, "PREPARED_BYTES", 100)
                return load(db, *args, **kwargs)
        return load(db, *args, **kwargs)

    monkeypatch.setattr(effects_captures, "load_effects_inputs", refuse_snapshot)
    refused = _change_control(study)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "inputs_changed"
    assert study.client.get(path).json() == before
