"""The stuck-state report lists rows past their deadline or without an owner and changes nothing."""

import json
import sys
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import stuck_states
from app.models.domain import (
    ResponseJob,
    ResponseJobAttempt,
    RetainedStorageCapacity,
    ScientificStorageReservation,
)
from app.workers import response_control
from app.workers.process_identity import HostIdentity
from app.workers.response_control import claim_next_attempt
from tests.response_fixtures import _queued_jobs, responses as responses

pytestmark = pytest.mark.integration


def _claim_under(engine, host):
    with Session(engine) as db:
        return claim_next_attempt(db, host=host, supervisor_pid=4242, supervisor_start_ticks=1)


def _reservation_aged(engine, workspace_id, age):
    with Session(engine) as db:
        capacity = db.get(RetainedStorageCapacity, 1)
        if capacity is None:
            capacity = RetainedStorageCapacity(
                id=1, volume_device=1, minimum_free_bytes=0, reserved_bytes=0,
                measurement_digest="0" * 64,
            )
            db.add(capacity)
        request_id = uuid4()
        reservation = ScientificStorageReservation(
            workspace_id=workspace_id, request_id=request_id, attempt_id=request_id,
            purpose="upload", byte_ceiling=100, remaining_bytes=100,
            created_at=func.now() - age,
        )
        db.add(reservation)
        capacity.reserved_bytes += 100
        db.commit()
        return reservation.id


def _snapshot(engine):
    with Session(engine) as db:
        rows = [
            db.execute(select(*columns)).all()
            for columns in (
                (ResponseJobAttempt.id, ResponseJobAttempt.released_at, ResponseJobAttempt.finished_at),
                (ResponseJob.id, ResponseJob.state, ResponseJob.control_revision),
                (ScientificStorageReservation.id, ScientificStorageReservation.state,
                 ScientificStorageReservation.remaining_bytes),
                (RetainedStorageCapacity.id, RetainedStorageCapacity.reserved_bytes),
            )
        ]
    return [sorted(map(tuple, table)) for table in rows]


def _report(database_url, live, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setattr(sys, "argv", [
        "stuck_states", "--boot-id", str(live.boot_id),
        "--pid-namespace-inode", str(live.pid_namespace_inode),
    ])
    assert stuck_states.main() == 0
    return json.loads(capsys.readouterr().out)


def test_report_lists_an_overdue_reservation_and_attempts_without_their_runtime(
    responses, guarded_database, monkeypatch, capsys
):
    client, engine, actor, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=3)
    monkeypatch.setattr(response_control, "ACTIVE_LIMIT_PER_WORKSPACE", 3)
    live = HostIdentity(boot_id=uuid4(), pid_namespace_inode=4026532001, service_instance_id=uuid4())
    local = _claim_under(engine, live)
    other_namespace = _claim_under(engine, HostIdentity(live.boot_id, 4026532002, uuid4()))
    other_boot = _claim_under(engine, HostIdentity(uuid4(), live.pid_namespace_inode, uuid4()))
    workspace_id = actor.active_workspace.id
    overdue = _reservation_aged(engine, workspace_id, timedelta(days=2))
    _reservation_aged(engine, workspace_id, timedelta(0))
    before = _snapshot(engine)

    report = _report(guarded_database.database_url, live, monkeypatch, capsys)

    reservations = [row for row in report["rows"] if row["machine"] == "storage_reservation"]
    assert [(row["reservation_id"], row["stuck"]) for row in reservations] == [
        (str(overdue), "past_deadline")
    ]
    attempts = {
        row["attempt_id"]: row for row in report["rows"] if row["machine"] == "contained_attempt"
    }
    assert set(attempts) == {str(other_namespace.attempt_id), str(other_boot.attempt_id)}
    assert str(local.attempt_id) not in attempts
    assert {row["stuck"] for row in attempts.values()} == {"owner_absent"}
    assert attempts[str(other_namespace.attempt_id)]["differs"] == "pid_namespace"
    assert attempts[str(other_boot.attempt_id)]["differs"] == "boot"
    assert attempts[str(other_boot.attempt_id)]["owner_id"] == str(other_boot.job_id)
    assert report["counts"] == {"storage_reservation": 1, "contained_attempt": 2, "corpus_load": 0}
    assert _snapshot(engine) == before


def test_report_requires_both_identity_options_or_neither(guarded_database, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", guarded_database.database_url)
    monkeypatch.setattr(sys, "argv", ["stuck_states", "--boot-id", str(uuid4())])
    with pytest.raises(SystemExit) as refused:
        stuck_states.main()
    assert refused.value.code == 2
    assert "together" in capsys.readouterr().err
