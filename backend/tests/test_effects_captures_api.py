"""Effects evidence at completion and before analysis plan changes."""

import json
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.digests import sha256_hex
from app.db import transaction_budget
from app.db.seeds.workspaces import (
    COMPANY_HISTORY_ID,
    COMPANY_SCIENTIST_USER_ID,
    DEVELOPER_USER_ID,
    DEVELOPMENT_SANDBOX_ID,
)
from app.models.analysis_plans import ExperimentAnalysisPlanRevision
from app.models.domain import CommandReceipt, Measurement, MeasurementNormalized, Run
from app.models.effects_captures import ExperimentEffectsCapture
from app.services import prepared_study
from app.services.effects.retained import captures as effects_captures
from app.services.effects.retained import inputs as study_effects_inputs
from app.services.effects.retained import read as effects_read
from app.services.scientific_admission import admit_preparation, finish_preparation
from tests.analysis_plan_fixtures import study as study
from tests.channel_eligibility_fixtures import rewrite_run_channels
from tests.migration_fixtures import _refused
from tests.response_fixtures import _etag, _versions
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_analysis_plans_api import _new_experiment

pytestmark = pytest.mark.integration


def _add_responses(study, *labels, scale="raw"):
    spec = _versions(study.client, study.experiment_id)["Peak"]["active_spec"]["spec"]
    study.write(
        "PUT",
        "/responses",
        {
            "responses": [
                {"label": label, "position": i, "spec": spec, "analysis_scale": scale}
                for i, label in enumerate(labels, start=2)
            ]
        },
    )


def _effects(study):
    answer = study.client.get(study.root + "/effects")
    assert answer.status_code == 200, answer.text
    return {item["response_id"]: item for item in answer.json()["responses"]}


def _complete(study, **extra):
    study.write(
        "POST", "/transitions", {"action": "complete", "conclusion": "Retained Effects", **extra}
    )
    return _completion(study)


def _completion(study):
    path = study.root + "/completion-snapshots"
    snapshot_id = study.client.get(path).json()["snapshots"][0]["id"]
    answered = study.client.get(f"{path}/{snapshot_id}")
    assert answered.status_code == 200, answered.text
    return answered.json()


def _captures(study):
    return study.client.get(study.root + "/analysis-plan").json()["current"]["effects_captures"]


def _capture_path(study, identity):
    return study.root + f"/effects/captures/{identity}"


def _assert_payload(actual, live):
    assert json.dumps(actual, separators=(",", ":")) == json.dumps(live, separators=(",", ":"))


def _model_revision_request(study):
    path = study.root + "/analysis-plan"
    body = {"document": {"schema_version": 1, "effects_model": "main_effects"}}
    headers = {
        "Idempotency-Key": str(uuid4()),
        "If-Match": _etag(study.client, study.experiment_id),
    }
    return path, body, headers


@pytest.mark.parametrize("published", [False, True], ids=["plain_revision", "captures_effects"])
def test_plan_revision_takes_an_admission_slot_only_for_capture(study, published):
    if published:
        study.refresh(study.run_ids)
    with Session(study.engine) as db, db.begin():
        tokens = [
            admit_preparation(
                db,
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                principal_id=DEVELOPER_USER_ID,
                ttl_seconds=60,
            ).token
            for _ in range(2)
        ]

    try:
        path, body, headers = _model_revision_request(study)
        answer = study.client.put(path, json=body, headers=headers)

        if published:
            assert answer.status_code == 429, answer.text
            assert answer.json()["detail"]["code"] == "preparation_concurrency_exceeded"
        else:
            assert answer.status_code == 200, answer.text
            assert _captures(study) == {}
    finally:
        with Session(study.engine) as db, db.begin():
            for token in tokens:
                finish_preparation(db, token)


@pytest.mark.parametrize("jump", [0, 3600], ids=["no_jump", "clock_jump"])
def test_plan_revision_capture_fit_can_outlast_command_budget(study, monkeypatch, jump):
    study.refresh(study.run_ids)
    before = _effects(study)
    (response_id,) = before
    assert before[response_id]["outcome"] == "fitted"
    elapsed = 0
    fits = 0
    fit = study_effects_inputs.study_effects

    def fit_after_clock_jump(*args, **kwargs):
        nonlocal elapsed, fits
        elapsed += jump
        fits += 1
        return fit(*args, **kwargs)

    monkeypatch.setattr(transaction_budget, "monotonic", lambda: elapsed)
    monkeypatch.setattr(study_effects_inputs, "study_effects", fit_after_clock_jump)

    path, body, headers = _model_revision_request(study)
    answer = study.client.put(path, json=body, headers=headers)

    assert answer.status_code == 200, answer.text
    kept = study.client.get(_capture_path(study, _captures(study)[response_id]))
    assert kept.status_code == 200, kept.text
    _assert_payload(kept.json()["response"], before[response_id])
    assert fits == 1


@pytest.mark.parametrize("change_control", [False, True], ids=["model", "control"])
def test_plan_revision_refuses_changed_inputs_and_accepts_retry_with_same_key(
    study, monkeypatch, change_control
):
    study.refresh(study.run_ids)
    path, body, headers = _model_revision_request(study)
    if change_control:
        path = study.root + "/design-units"
        unit = study.client.get(path).json()["units"][0]
        body = {"units": [{"id": unit["id"], "sample_role": "control"}]}
    load = effects_captures.load_effects_inputs
    loads = []

    def load_with_changed_label(*args, **kwargs):
        inputs = load(*args, **kwargs)
        loads.append(inputs)
        if len(loads) == 2:
            inputs.study.responses[0] = inputs.study.responses[0].model_copy(
                update={"label": "Changed after preparation"}
            )
        return inputs

    monkeypatch.setattr(effects_captures, "load_effects_inputs", load_with_changed_label)
    revision_ids = select(ExperimentAnalysisPlanRevision.id).where(
        ExperimentAnalysisPlanRevision.experiment_id == study.experiment_id
    )
    capture_ids = select(ExperimentEffectsCapture.id).where(
        ExperimentEffectsCapture.experiment_id == study.experiment_id
    )
    receipt_ids = select(CommandReceipt.id).where(
        CommandReceipt.idempotency_key == headers["Idempotency-Key"]
    )
    with Session(study.engine) as db:
        before = set(db.scalars(revision_ids))

    refused = study.client.put(path, json=body, headers=headers)

    assert refused.status_code == 409, refused.text
    assert refused.json() == {"detail": {"code": "inputs_changed"}}
    assert refused.headers["Retry-After"] == "1"
    assert len(loads) == 2
    if change_control:
        assert study.client.get(path).json()["units"][0]["sample_role"] == "treatment"
    with Session(study.engine) as db:
        assert set(db.scalars(revision_ids)) == before
        assert db.scalars(capture_ids).all() == []
        assert db.scalars(receipt_ids).all() == []

    retried = study.client.put(path, json=body, headers=headers)

    assert retried.status_code == 200, retried.text
    with Session(study.engine) as db:
        assert len(set(db.scalars(revision_ids)) - before) == 1
        assert len(db.scalars(capture_ids).all()) == 1
        assert str(db.scalars(receipt_ids).one()) == retried.json()["receipt_id"]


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


def test_control_revision_retains_each_response_when_only_the_joint_read_is_too_large(
    study, monkeypatch
):
    _add_responses(study, "Yield")
    study.refresh(study.run_ids)
    study.refresh(study.run_ids, "Yield")
    before = _effects(study)
    assert len(before) == 2
    path = study.root + "/effects"
    sizes = [len(study.client.get(path, params={"response_ids": key}).content) for key in before]
    monkeypatch.setattr(effects_read, "PREPARED_BYTES", max(sizes) + 10)
    assert study.client.get(path).status_code == 413
    answer = _change_control(study)
    assert answer.status_code == 200, answer.text
    captures = _captures(study)
    assert set(captures) == set(before)
    for key, capture in captures.items():
        kept = study.client.get(_capture_path(study, capture))
        _assert_payload(kept.json()["response"], before[key])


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


def test_plan_revision_replays_its_receipt_without_loading_effects(study, monkeypatch):
    study.refresh(study.run_ids)
    path, body, headers = _model_revision_request(study)
    loads = 0
    load = effects_captures.load_effects_inputs

    def count_loads(*args, **kwargs):
        nonlocal loads
        loads += 1
        return load(*args, **kwargs)

    monkeypatch.setattr(effects_captures, "load_effects_inputs", count_loads)
    first = study.client.put(path, json=body, headers=headers)
    assert first.status_code == 200, first.text
    assert loads == 2

    replay = study.client.put(path, json=body, headers=headers)

    assert replay.status_code == 200, replay.text
    assert replay.headers["Command-Replayed"] == "true"
    assert replay.json() == first.json()
    assert loads == 2


@pytest.mark.parametrize("version", [15, 17])
def test_older_capture_reads_its_original_fit(study, version):
    study.refresh(study.run_ids)
    snapshot = _complete(study, acknowledge_incomplete=True, reason="Reference has no result")
    [capture] = snapshot["effects_captures"]
    response = capture["response"]
    fit = response["fit"]
    fit["model_version"] = version
    if version == 15:
        for field in ("supported_region", "candidates", "blocks_differ"):
            fit.pop(field, None)
        response["choices"] = [
            choice for choice in response["choices"] if choice["key"] != "effects_supported_region"
        ]
    payload = json.dumps(response)
    identity = uuid4()
    with study.engine.begin() as connection:
        connection.execute(
            text("""
                INSERT INTO experiment_effects_captures
                    (id, experiment_id, workspace_id, response_id, plan_revision_id, payload,
                     payload_digest, inputs_digest, model_version, cause)
                SELECT :identity, experiment_id, workspace_id, response_id, plan_revision_id,
                       :payload, :digest, inputs_digest, :version, cause
                FROM experiment_effects_captures WHERE id = :source
            """),
            {
                "identity": identity,
                "source": capture["id"],
                "payload": payload,
                "digest": sha256_hex(payload.encode()),
                "version": version,
            },
        )

    answer = study.client.get(_capture_path(study, identity))

    assert answer.status_code == 200, answer.text
    assert answer.json()["model_version"] == version
    _assert_payload(answer.json()["response"], response)


def test_completion_freezes_fits_and_refusals_and_survives_a_data_change(study):
    _add_responses(study, "Yield")
    spec = _versions(study.client, study.experiment_id)["Peak"]["active_spec"]["spec"]
    study.write(
        "PUT",
        "/responses",
        {
            "responses": [
                {"label": "Log peak", "position": 3, "spec": spec, "analysis_scale": "log"}
            ]
        },
    )
    with Session(study.engine) as db:
        for measurement in db.scalars(
            select(Measurement).where(
                Measurement.run_id == study.run_ids[0], Measurement.time_hours < 2
            )
        ):
            measurement.value_numeric = 0
            db.get_one(
                MeasurementNormalized, measurement.normalized_measurement_id
            ).value_numeric = 0
        rewrite_run_channels(db, study.run_ids[0])
        db.get_one(Run, study.run_ids[0]).data_revision += 1
        db.commit()
    for label in ("Peak", "Yield", "Log peak"):
        study.refresh(study.run_ids, label)

    before = _effects(study)
    snapshot = _complete(study, acknowledge_incomplete=True, reason="Reference has no result")
    pins = snapshot["response_manifest"]["effects"]
    peak, second, refused = pins
    peak_id, yield_id, log_id = before
    assert (peak["response_id"], second["response_id"]) == (peak_id, yield_id)
    assert peak["capture_id"] != second["capture_id"]
    assert refused == {
        "response_id": log_id,
        "capture_id": None,
        "refusal": "non_positive_response",
    }
    assert before[refused["response_id"]]["refusal"]["reason"] == refused["refusal"]
    with study.engine.connect() as connection:
        assert connection.scalar(text("SELECT count(*) FROM experiment_effects_captures")) == 2
        assert (
            connection.scalar(text("SELECT count(*) FROM experiment_completion_effects_pins")) == 2
        )
    for pin, captured in zip(pins[:2], snapshot["effects_captures"], strict=True):
        assert captured["id"] == pin["capture_id"]
        assert captured["cause"] == "completion"
        _assert_payload(captured["response"], before[pin["response_id"]])
        fetched = study.client.get(_capture_path(study, captured["id"]))
        assert fetched.status_code == 200, fetched.text
        assert fetched.json() == captured

    with Session(study.engine) as db:
        reading = db.scalars(
            select(Measurement).where(
                Measurement.run_id == study.run_ids[0], Measurement.time_hours == 1
            )
        ).one()
        reading.value_numeric = 5
        db.get_one(MeasurementNormalized, reading.normalized_measurement_id).value_numeric = 5
        rewrite_run_channels(db, study.run_ids[0])
        db.get_one(Run, study.run_ids[0]).data_revision += 1
        db.commit()
    live = _effects(study)[peak["response_id"]]
    assert live["withheld"] == "responses_not_current"
    assert live["inputs_digest"] != before[peak["response_id"]]["inputs_digest"]
    assert _completion(study) == snapshot


def test_repeated_completion_reuses_the_first_capture(study):
    study.refresh(study.run_ids)
    extra = {"acknowledge_incomplete": True, "reason": "Reference has no result"}
    first = _complete(study, **extra)
    study.write("POST", "/transitions", {"action": "reopen", "reason": "Review"})
    second = _complete(study, **extra)
    assert second["id"] != first["id"]
    assert second["effects_captures"] == first["effects_captures"]
    with study.engine.connect() as connection:
        assert connection.scalar(text("SELECT count(*) FROM experiment_effects_captures")) == 1
        assert (
            connection.scalar(text("SELECT count(*) FROM experiment_completion_effects_pins")) == 2
        )


@pytest.mark.parametrize("study", ["factorial"], indirect=True)
def test_analysis_plan_retains_only_affected_responses_with_results(study):
    _add_responses(study, "Yield", "Uncomputed")
    baseline = {"schema_version": 1, "effects_model": "two_factor_interactions"}
    study.write("PUT", "/analysis-plan", {"document": baseline})
    assert _captures(study) == {}
    study.refresh(study.run_ids)
    study.refresh(study.run_ids, "Yield")

    before = _effects(study)
    revised = {**baseline, "effects_model": "main_effects"}
    study.write("PUT", "/analysis-plan", {"document": revised})
    captured = _captures(study)
    assert {before[key]["label"] for key in captured} == {"Peak", "Yield"}
    for response_id, capture_id in captured.items():
        kept = study.client.get(_capture_path(study, capture_id)).json()
        assert kept["cause"] == "plan_revision"
        _assert_payload(kept["response"], before[response_id])
        assert kept["response"]["fit"]["model"] == "two_factor_interactions"

    before = _effects(study)
    dose = study.client.get(study.root + "/factors").json()["factors"][0]["id"]
    target_id = next(key for key, item in before.items() if item["label"] == "Yield")
    target = {
        "response_id": target_id,
        "factor_id": dose,
        "level": "10",
        "reference_level": "2",
        "low": -2,
        "high": 2,
    }
    study.write("PUT", "/analysis-plan", {"document": {**revised, "equivalence_targets": [target]}})
    captured = _captures(study)
    assert set(captured) == {target_id}
    capture_id = captured[target_id]
    kept = study.client.get(_capture_path(study, capture_id)).json()["response"]
    _assert_payload(kept, before[target_id])
    assert kept["fit"]["equivalence"] == []
    assert _effects(study)[target_id]["fit"]["equivalence"]


def test_capture_reads_and_rows_enforce_scope_and_retention(study, api_client, principal_factory):
    study.refresh(study.run_ids)
    snapshot = _complete(study, acknowledge_incomplete=True, reason="Reference has no result")
    [capture] = snapshot["effects_captures"]
    capture_id = capture["id"]
    outsider = api_client(
        principal=principal_factory(
            "scientist",
            id=COMPANY_SCIENTIST_USER_ID,
            principal_type="user",
            roles=["scientist"],
            workspace_id=COMPANY_HISTORY_ID,
        )
    )
    foreign = _new_experiment(study.client)
    for client, path in (
        (outsider, _capture_path(study, capture_id)),
        (study.client, f"/api/experiments/{foreign}/effects/captures/{capture_id}"),
    ):
        hidden = client.get(path)
        assert hidden.status_code == 404
        assert hidden.json() == {"detail": {"code": "not_found"}}
    assert (
        _refused(
            study.engine,
            """
        INSERT INTO experiment_effects_captures
            (id, experiment_id, workspace_id, response_id, plan_revision_id,
             payload, payload_digest, inputs_digest, model_version, cause)
        SELECT :other, :foreign, workspace_id, response_id, plan_revision_id,
               payload, 'other', inputs_digest, model_version, cause
        FROM experiment_effects_captures WHERE id = :id
    """,
            {"id": capture_id, "other": uuid4(), "foreign": foreign},
        )[0]
        == "23503"
    )
    assert (
        _refused(
            study.engine,
            """
        INSERT INTO experiment_analysis_plan_effects_pins
            (plan_revision_id, response_id, experiment_id, workspace_id, capture_id)
        SELECT :revision, response_id, :foreign, workspace_id, id
        FROM experiment_effects_captures WHERE id = :id
    """,
            {"id": capture_id, "revision": uuid4(), "foreign": foreign},
        )[0]
        == "23503"
    )
    for mutation in (
        "UPDATE experiment_effects_captures SET model_version = model_version + 1 WHERE id = :id",
        "DELETE FROM experiment_effects_captures WHERE id = :id",
        "DELETE FROM experiment_completion_effects_pins WHERE capture_id = :id",
    ):
        assert _refused(study.engine, mutation, {"id": capture_id})[0] == "23514"
