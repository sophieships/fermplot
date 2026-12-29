"""Archiving or restoring a study run changes the evidence behind saved Effects."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import Run
from app.services import artifacts
from app.services.artifact_input_pins import frozen_edge
from app.services.artifact_preparation import input_vector_hash
from tests.analysis_plan_fixtures import (
    add_other_response,
    effects_artifact_spec,
    set_retained_peak,
)
from tests.analysis_plan_fixtures import enable_effects_artifacts as enable_effects_artifacts
from tests.analysis_plan_fixtures import study as study
from tests.artifact_fixtures import _create, _created_artifact, _detail
from tests.planning_fixtures import _planning_role
from tests.report_publication_fixtures import _add_board, _pin, _place, _publish, _published
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_effects_artifact_api import _command, _counts, _head

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("enable_effects_artifacts")]


@pytest.fixture
def move(study, scalar_fixture):
    """Archive or restore a run with the commands an admin uses."""
    _planning_role(study.engine, scalar_fixture.actor, "admin")

    def send(action, run_id):
        if action == "archive":
            answered = study.client.request(
                "DELETE",
                f"/api/runs/{run_id}",
                headers={"Idempotency-Key": str(uuid4())},
                params={"change_reason": "cleanup"},
            )
        else:
            answered = study.client.request(
                "PATCH",
                f"/api/runs/{run_id}",
                headers={"Idempotency-Key": str(uuid4())},
                json={"status": "draft", "change_reason": "correction"},
            )
        assert answered.status_code == 200, answered.text

    return send


def _state(freshness):
    return freshness["data_state"], freshness["reasons"]


@pytest.mark.parametrize("study", [("replicated-quadratic", "maximize")], indirect=True)
def test_archiving_and_restoring_a_run_stale_the_effects_saved_without_it(study, move, monkeypatch):
    monkeypatch.setenv("FEATURE_REPORTS_ENABLED", "true")
    _add_board(study.engine)
    spec = effects_artifact_spec(study)
    limited = add_other_response(study, study.experiment_id, primary=False, method="min:v1")
    study.write(
        "PUT",
        "/analysis-plan",
        {
            "document": {
                "schema_version": 1,
                "effects_model": "full_quadratic",
                "constrain_candidates": True,
                "response_limits": [{"response_id": limited, "upper": 2}],
            }
        },
    )
    with Session(study.engine) as db, db.begin():
        for index, (run_id, peak) in enumerate(
            zip(study.run_ids, (12, 14, 14, 16, 12, 14), strict=True)
        ):
            set_retained_peak(db, run_id, 1 + (0.05 if index % 2 else -0.05), hours=0)
            set_retained_peak(db, run_id, peak)
    outstanding = study.run_ids[-1]
    study.refresh(study.run_ids)
    study.refresh(study.run_ids[:-1], "Other response")

    def materialization(identity):
        read = study.client.get(f"/api/artifact-materializations/{identity}")
        assert read.status_code == 200, read.text
        return read.json()

    def place():
        artifact = _detail(study, artifact_id)
        items = [_pin("effects", artifact["artifact"], artifact["head_materialization"])]
        _place(study, items)
        return items

    def source_status(publication_id):
        read = study.client.get(f"/api/report-publications/{publication_id}")
        assert read.status_code == 200, read.text
        status = read.json()["publication"]["source_status"]
        return status["source_state"], status["reasons"]

    def refused_reasons(items):
        refused = _publish(study, items)
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"]["code"] == "publication_inputs_changed"
        return refused.json()["detail"]["reasons"]

    artifact_id = _created_artifact(study, spec)
    saved = _head(study, artifact_id)
    refusal = saved["payload"]["response"]["fit"]["candidate_refusal"]
    assert refusal["reason"] == "limited_response_not_fitted"
    assert _state(saved["freshness"]) == ("fresh", [])
    items = place()
    first_edition = _published(study, items).json()["result"]["id"]

    move("archive", outstanding)
    assert _state(_head(study, artifact_id)["freshness"]) == ("stale", ["run_archived"])
    assert source_status(first_edition) == ("newer", ["run_archived"])
    assert refused_reasons(items) == ["run_archived"]

    refreshed = _command(study, artifact_id, "refresh", {})
    assert refreshed.status_code == 200, refreshed.text
    current = _head(study, artifact_id)
    [candidate] = current["payload"]["response"]["fit"]["candidates"]
    assert candidate["limits"][0]["verdict"] == "pass"
    assert _state(current["freshness"]) == ("fresh", [])
    items = place()
    second_edition = _published(study, items).json()["result"]["id"]

    move("restore", outstanding)
    assert _state(_head(study, artifact_id)["freshness"]) == ("stale", ["context_changed"])
    assert source_status(second_edition) == ("newer", ["context_changed"])
    assert refused_reasons(items) == ["context_changed"]
    assert _state(materialization(saved["id"])["freshness"]) == ("fresh", [])
    assert source_status(first_edition) == ("current", [])

    refreshed = _command(study, artifact_id, "refresh", {})
    assert refreshed.status_code == 200, refreshed.text
    assert _head(study, artifact_id)["id"] == saved["id"]


def test_a_legacy_refusal_cannot_establish_membership_after_restoration(study, move):
    study.refresh(study.run_ids)
    move("archive", study.run_ids[0])
    spec = effects_artifact_spec(study)
    captured = _head(study, _created_artifact(study, spec))["payload"]
    refusal = {**captured, "model_version": 39, "inputs_digest": None}
    edge = {
        "edge_kind": "effects_capture",
        "experiment_id": study.experiment_id,
        "response_id": UUID(spec["response_id"]),
    }
    old = {"resolved_run_ids": [str(key) for key in study.run_ids]}
    move("restore", study.run_ids[0])
    legacy = frozen_edge(edge, old, refusal)
    refreshed = {**old, "archived_run_ids": []}
    active = frozen_edge(edge, refreshed, refusal)
    with Session(study.engine) as db:
        current = artifacts.read_input_vector(db, DEVELOPMENT_SANDBOX_ID, [legacy])
    assert artifacts.compare_input_vector([legacy], current) == ("stale", ["context_changed"])
    assert artifacts.compare_input_vector([active], current) == ("fresh", [])
    assert input_vector_hash((edge,), old) != input_vector_hash((edge,), refreshed)


def test_only_a_study_run_archived_after_the_save_stales_effects(study, move):
    study.refresh(study.run_ids)
    move("archive", study.run_ids[0])
    artifact_id = _created_artifact(study, effects_artifact_spec(study))
    assert _state(_head(study, artifact_id)["freshness"]) == ("fresh", [])

    move("archive", study.reference_id)
    assert _state(_head(study, artifact_id)["freshness"]) == ("fresh", [])

    move("archive", study.run_ids[1])
    move("restore", study.run_ids[0])
    assert _state(_head(study, artifact_id)["freshness"]) == (
        "stale",
        ["context_changed", "run_archived"],
    )


@pytest.mark.parametrize("change", ["archive", "restore"])
def test_a_move_between_preparation_and_the_fence_publishes_nothing(study, monkeypatch, change):
    run_id = study.run_ids[0]

    def set_status(status):
        with Session(study.engine) as db, db.begin():
            db.get_one(Run, run_id).status = status

    study.refresh(study.run_ids)
    if change == "restore":
        set_status("archived")
    spec = effects_artifact_spec(study)
    prepare = artifacts.prepare

    def prepare_then_move(*args, **kwargs):
        prepared = prepare(*args, **kwargs)
        set_status("archived" if change == "archive" else "draft")
        return prepared

    monkeypatch.setattr(artifacts, "prepare", prepare_then_move)
    refused = _create(study, spec)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == {"code": "inputs_changed"}
    assert _counts(study) == (0, 0, 0, 0)
