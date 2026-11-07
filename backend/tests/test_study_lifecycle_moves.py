"""Lifecycle moves made by binding, moving in and classifying a legacy study."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import AuditLog, CommandReceipt, Experiment, ExperimentChange

from tests.planning_fixtures import (
    planning as planning,
    _binding_command,
    _create,
    _execution_rows,
    _move_request,
    _planning_role,
    _transition,
)

pytestmark = pytest.mark.integration

_START_FIELDS = ("status", "started_at")


def _start_evidence(client, engine, experiment_id):
    read = client.get(f"/api/experiments/{experiment_id}").json()
    with Session(engine) as db:
        change = (
            db.query(ExperimentChange)
            .filter(ExperimentChange.experiment_id == UUID(experiment_id))
            .order_by(ExperimentChange.record_revision.desc())
            .first()
        )
        audit = db.query(AuditLog).filter(AuditLog.id == change.audit_log_id).one()
        receipt = db.get(CommandReceipt, change.receipt_id)
        return {
            "before": {field: change.before_snapshot[field] for field in _START_FIELDS},
            "after_status": change.after_snapshot["status"],
            "after_started_at": change.after_snapshot["started_at"] is not None,
            "read_status": read["status"],
            "read_started": read["started_at"] is not None,
            "change_revision": str(change.record_revision) == read["record_revision"],
            "audited": set(_START_FIELDS) <= set(audit.after_json["changed_fields"]),
            "audit_change": audit.after_json["change_id"] == str(change.id),
            "receipt_committed": receipt is not None and receipt.status_code == 200,
        }


def test_bind_and_move_in_record_the_start_the_start_command_records(planning):
    client, engine, _ = planning
    started, bound, moved = (
        _create(client, key=str(uuid4())).json()["result"]["id"] for _ in range(3)
    )
    assert _transition(client, started, {"action": "start"}).status_code == 200
    expected = _start_evidence(client, engine, started)
    assert expected["before"] == {"status": "planned", "started_at": None}
    assert expected["after_status"] == expected["read_status"] == "active"
    runs = _execution_rows(engine, statuses=("completed", "completed"))
    binding = _binding_command(
        client, bound, {"bindings": [{"run_id": runs[0], "unit": {"sample_role": "control"}}]}
    )
    assert binding.status_code == 200, binding.text
    move, _ = _move_request(client, [{
        "run_id": runs[1], "expected_home_experiment_id": None,
        "experiment_id": moved, "unit": {"sample_role": "treatment"},
    }])
    assert move.status_code == 200, move.text
    assert _start_evidence(client, engine, bound) == expected
    assert _start_evidence(client, engine, moved) == expected


def _legacy_with_home_run(engine):
    legacy_id = uuid4()
    with Session(engine) as db:
        db.add(Experiment(
            id=legacy_id, workspace_id=DEVELOPMENT_SANDBOX_ID, name="Imported",
            status="legacy", legacy_status="prototype",
        ))
        db.commit()
    _execution_rows(engine, experiment_id=legacy_id)
    return str(legacy_id)


def _classify(client, experiment_id, target, **fields):
    return _transition(client, experiment_id, {
        "action": "classify_legacy", "target_status": target,
        "reason": "Historical record reviewed", **fields,
    })


_CONCLUDED = {"conclusion": "Historical outcome", "acknowledge_incomplete": True}


@pytest.mark.parametrize(
    "prior, fields",
    [("planned", {}), ("active", {}), ("completed", _CONCLUDED)],
)
def test_a_legacy_study_classified_as_archived_restores_to_its_recorded_status(
    planning, prior, fields
):
    client, engine, actor = planning
    _planning_role(engine, actor, "admin")
    legacy_id = _legacy_with_home_run(engine)
    classified = _classify(client, legacy_id, "archived", archived_from_status=prior, **fields)
    assert classified.status_code == 200, classified.text
    archived = client.get(f"/api/experiments/{legacy_id}").json()
    assert (archived["status"], archived["archived_from_status"]) == ("archived", prior)
    snapshots = client.get(f"/api/experiments/{legacy_id}/completion-snapshots").json()
    assert snapshots["total"] == (prior == "completed")
    assert (archived["completed_at"] is not None) == (prior == "completed")
    restored = _transition(client, legacy_id, {"action": "restore", "reason": "Back in use"})
    assert restored.status_code == 200, restored.text
    assert client.get(f"/api/experiments/{legacy_id}").json()["status"] == prior


def test_a_legacy_study_classified_as_completed_records_its_completion(planning):
    client, engine, actor = planning
    _planning_role(engine, actor, "admin")
    legacy_id = _legacy_with_home_run(engine)
    classified = _classify(client, legacy_id, "completed", **_CONCLUDED)
    assert classified.status_code == 200, classified.text
    completed = client.get(f"/api/experiments/{legacy_id}").json()
    assert completed["status"] == "completed" and completed["completed_at"] is not None
    snapshots = client.get(f"/api/experiments/{legacy_id}/completion-snapshots").json()
    assert snapshots["total"] == 1
    snapshot = snapshots["snapshots"][0]
    assert snapshot["conclusion"] == "Historical outcome"
    assert snapshot["reason"] == "Historical record reviewed"
    assert snapshot["record_revision"] == completed["record_revision"]


@pytest.mark.parametrize(
    "target, fields",
    [
        ("archived", {}),
        ("completed", {}),
        ("archived", {"archived_from_status": "completed"}),
        ("active", {"archived_from_status": "planned"}),
        ("planned", {"conclusion": "Not a completion"}),
    ],
)
def test_classification_refuses_fields_its_target_does_not_take(planning, target, fields):
    client, engine, actor = planning
    _planning_role(engine, actor, "admin")
    legacy_id = _legacy_with_home_run(engine)
    refused = _classify(client, legacy_id, target, **fields)
    assert refused.status_code == 422, refused.text
    assert client.get(f"/api/experiments/{legacy_id}").json()["status"] == "legacy"
