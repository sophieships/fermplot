"""Effects evidence at completion and before analysis plan changes."""

import json
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.digests import sha256_hex
from app.db.seeds.workspaces import COMPANY_HISTORY_ID, COMPANY_SCIENTIST_USER_ID
from app.models.domain import Measurement, MeasurementNormalized, Run
from tests.analysis_plan_fixtures import study as study
from tests.channel_eligibility_fixtures import rewrite_run_channels
from tests.migration_fixtures import _refused
from tests.response_fixtures import _versions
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
