"""Lifecycle moves made by binding, moving in and transitioning a study."""

from datetime import UTC, datetime, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.domain import AuditLog, CommandReceipt, Experiment, ExperimentChange
from tests.planning_fixtures import (
    _binding_command,
    _create,
    _execution_rows,
    _move_request,
    _planning_role,
    _transition,
)
from tests.planning_fixtures import (
    planning as planning,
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
        started_at = db.get_one(Experiment, UUID(experiment_id)).started_at
        return {
            "before": {field: change.before_snapshot[field] for field in _START_FIELDS},
            "after_status": change.after_snapshot["status"],
            "after_started_at": change.after_snapshot["started_at"]
            == started_at.astimezone(timezone.utc).isoformat(),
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
    assert expected["after_started_at"] is True
    runs = _execution_rows(engine, statuses=("completed", "completed"))
    binding = _binding_command(
        client, bound, {"bindings": [{"run_id": runs[0], "unit": {"sample_role": "control"}}]}
    )
    assert binding.status_code == 200, binding.text
    move, _ = _move_request(
        client,
        [
            {
                "run_id": runs[1],
                "expected_home_experiment_id": None,
                "experiment_id": moved,
                "unit": {"sample_role": "treatment"},
            }
        ],
    )
    assert move.status_code == 200, move.text
    assert _start_evidence(client, engine, bound) == expected
    assert _start_evidence(client, engine, moved) == expected


def test_reopen_and_restore_keep_the_last_completion_and_archive_times(planning):
    client, engine, actor = planning
    _planning_role(engine, actor, "admin")
    study = _create(client).json()["result"]["id"]
    run_id = _execution_rows(engine)[0]
    binding = _binding_command(
        client, study, {"bindings": [{"run_id": run_id, "unit": {"sample_role": "control"}}]}
    )
    assert binding.status_code == 200, binding.text
    moves = (
        {
            "action": "complete",
            "conclusion": "Done",
            "acknowledge_incomplete": True,
            "reason": "Responses unavailable",
        },
        {"action": "reopen", "reason": "More runs"},
        {"action": "archive", "reason": "Paused"},
        {"action": "restore", "reason": "Resumed"},
    )
    reads = []
    for body in moves:
        moved = _transition(client, study, body)
        assert moved.status_code == 200, moved.text
        reads.append(client.get(f"/api/experiments/{study}").json())
    completed, reopened, archived, restored = reads
    assert reopened["status"] == restored["status"] == "active"
    assert reopened["completed_at"] == completed["completed_at"] is not None
    assert restored["archived_at"] == archived["archived_at"] is not None
    assert restored["completed_at"] == completed["completed_at"]
    assert restored["archived_from_status"] is None


def _latest_change(engine, experiment_id):
    with Session(engine) as db:
        return (
            db.query(ExperimentChange)
            .filter(ExperimentChange.experiment_id == UUID(experiment_id))
            .order_by(ExperimentChange.record_revision.desc())
            .first()
        )


def test_each_lifecycle_time_is_the_database_clock_of_its_move(planning):
    client, engine, actor = planning
    _planning_role(engine, actor, "admin")
    study = _create(client).json()["result"]["id"]
    run_id = _execution_rows(engine)[0]
    binding = _binding_command(
        client, study, {"bindings": [{"run_id": run_id, "unit": {"sample_role": "control"}}]}
    )
    assert binding.status_code == 200, binding.text
    clocks = {"started_at": _latest_change(engine, study).created_at}
    for field, body in (
        (
            "completed_at",
            {
                "action": "complete",
                "conclusion": "Done",
                "acknowledge_incomplete": True,
                "reason": "Responses unavailable",
            },
        ),
        ("archived_at", {"action": "archive", "reason": "Paused"}),
    ):
        assert _transition(client, study, body).status_code == 200
        clocks[field] = _latest_change(engine, study).created_at
    with Session(engine) as db:
        row = db.get_one(Experiment, UUID(study))
        assert {field: getattr(row, field) for field in clocks} == clocks


def test_authored_experiment_dates_survive_binding_and_completion(planning):
    client, engine, _ = planning
    created = _create(client)
    assert created.status_code == 201, created.text
    study = created.json()["result"]["id"]
    read = client.get(f"/api/experiments/{study}").json()
    assert (read["status"], read["started_at"]) == ("planned", None)
    started = _transition(client, study, {"action": "start", "started_at": "2026-06-06T09:00:00Z"})
    assert started.status_code == 200, started.text
    assert _latest_change(engine, study).after_snapshot["started_at"] == "2026-06-06T09:00:00+00:00"
    run = _execution_rows(engine)[0]
    binding = _binding_command(
        client, study, {"bindings": [{"run_id": run, "unit": {"sample_role": "control"}}]}
    )
    assert binding.status_code == 200, binding.text
    completed = _transition(
        client,
        study,
        {
            "action": "complete",
            "completed_at": "2026-06-09T15:00:00Z",
            "conclusion": "Done",
            "acknowledge_incomplete": True,
            "reason": "Responses unavailable",
        },
    )
    assert completed.status_code == 200, completed.text
    read = client.get(f"/api/experiments/{study}").json()
    assert datetime.fromisoformat(read["started_at"]) == datetime(2026, 6, 6, 9, tzinfo=UTC)
    assert datetime.fromisoformat(read["completed_at"]) == datetime(2026, 6, 9, 15, tzinfo=UTC)
    change = _latest_change(engine, study)
    assert change.after_snapshot["completed_at"] == "2026-06-09T15:00:00+00:00"


def test_creation_refuses_an_authored_start(planning):
    client, _, _ = planning
    refused = _create(client, started_at="2026-06-06T09:00:00Z")
    assert refused.status_code == 422, refused.text
    assert client.get("/api/experiments").json()["total"] == 0


def test_start_refuses_a_future_date(planning):
    client, _, _ = planning
    study = _create(client).json()["result"]["id"]
    refused = _transition(client, study, {"action": "start", "started_at": "2099-01-01T00:00:00Z"})
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == {
        "code": "design_validation_failed",
        "errors": [{"pointer": "/started_at", "code": "datetime_future"}],
        "error_total": 1,
    }
    read = client.get(f"/api/experiments/{study}").json()
    assert (read["status"], read["started_at"]) == ("planned", None)


@pytest.mark.parametrize(
    ("completed_at", "code"),
    [
        ("2099-01-01T00:00:00Z", "datetime_future"),
        ("2026-06-05T09:00:00Z", "completion_before_start"),
    ],
    ids=["future", "before-start"],
)
def test_completion_refuses_a_date_outside_the_study_bounds(planning, completed_at, code):
    client, engine, _ = planning
    created = _create(client)
    assert created.status_code == 201, created.text
    study = created.json()["result"]["id"]
    started = _transition(client, study, {"action": "start", "started_at": "2026-06-06T09:00:00Z"})
    assert started.status_code == 200, started.text
    run = _execution_rows(engine)[0]
    binding = _binding_command(
        client, study, {"bindings": [{"run_id": run, "unit": {"sample_role": "control"}}]}
    )
    assert binding.status_code == 200, binding.text
    refused = _transition(
        client,
        study,
        {
            "action": "complete",
            "completed_at": completed_at,
            "conclusion": "Done",
            "acknowledge_incomplete": True,
            "reason": "Responses unavailable",
        },
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == {
        "code": "design_validation_failed",
        "errors": [{"pointer": "/completed_at", "code": code}],
        "error_total": 1,
    }
    read = client.get(f"/api/experiments/{study}").json()
    assert (read["status"], read["completed_at"]) == ("active", None)
