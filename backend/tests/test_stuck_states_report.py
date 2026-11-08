"""The stuck-state report lists rows past their deadline or without an owner and changes nothing."""

import json
import sys
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text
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
from tests.response_fixtures import _queued_jobs, claim_under, responses as responses

pytestmark = [pytest.mark.core, pytest.mark.integration]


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
    local = claim_under(engine, live)
    other_namespace = claim_under(engine, HostIdentity(live.boot_id, 4026532002, uuid4()))
    other_boot = claim_under(engine, HostIdentity(uuid4(), live.pid_namespace_inode, uuid4()))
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
    other_boot_id = attempts[str(other_boot.attempt_id)]["host_boot_id"]
    assert report["release_commands"] == [
        'sudo env "PATH=$PATH" "DATABASE_URL=$DATABASE_URL" '
        f"make release-stranded-attempts RELEASE_ARGS='{option}'"
        for option in ("--pid-namespace-inode 4026532002", f"--host-boot-id {other_boot_id}")
    ]
    assert report["counts"] == {
        "storage_reservation": 1,
        "contained_attempt": 2,
        "corpus_load": 0,
        "ingestion_job": 0,
        "uploaded_file": 0,
        "response_job": 0,
        "artifact_request": 0,
        "report_export": 0,
        "screening_batch": 0,
        "preparation_admission": 0,
    }
    assert _snapshot(engine) == before


def test_report_requires_both_identity_options_or_neither(guarded_database, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", guarded_database.database_url)
    monkeypatch.setattr(sys, "argv", ["stuck_states", "--boot-id", str(uuid4())])
    with pytest.raises(SystemExit) as refused:
        stuck_states.main()
    assert refused.value.code == 2
    assert "together" in capsys.readouterr().err


def _source(db, workspace_id, upload_status=None):
    upload_id = None
    if upload_status is not None:
        upload_id = db.execute(text(
            "INSERT INTO uploaded_files (workspace_id, filename, file_size, status) "
            "VALUES (:workspace, 'stuck.csv', 1, :status) RETURNING id"
        ), {"workspace": workspace_id, "status": upload_status}).scalar_one()
    run_id = db.execute(text(
        "INSERT INTO runs (workspace_id, name, status) VALUES (:workspace, 'stuck', 'draft') "
        "RETURNING id"
    ), {"workspace": workspace_id}).scalar_one()
    return db.execute(text(
        "INSERT INTO data_sources (workspace_id, run_id, uploaded_file_id, source_type) "
        "VALUES (:workspace, :run, :upload, 'csv') RETURNING id"
    ), {"workspace": workspace_id, "run": run_id, "upload": upload_id}).scalar_one(), upload_id


def _ingestion_job(db, source_id, status, *, lease_age=None, available_age="0", **flags):
    lease = (
        "'worker', gen_random_uuid(), now() - interval '%s', now()" % lease_age
        if lease_age is not None
        else "NULL, NULL, NULL, NULL"
    )
    return db.execute(text(
        "INSERT INTO ingestion_jobs (data_source_id, status, lease_owner, lease_token, "
        "lease_expires_at, heartbeat_at, available_at, terminal_failure, job_attempt) "
        f"VALUES (:source, :status, {lease}, now() - interval '{available_age}', "
        ":terminal, :attempt) RETURNING id"
    ), {
        "source": source_id, "status": status,
        "terminal": flags.get("terminal_failure", False), "attempt": flags.get("job_attempt", 0),
    }).scalar_one()


def test_report_lists_ingestion_jobs_and_uploads_that_no_owner_will_move(
    responses, guarded_database, monkeypatch, capsys
):
    _client, engine, actor, _catalogue = responses
    workspace_id = actor.active_workspace.id
    with Session(engine) as db:
        sources = [_source(db, workspace_id)[0] for _ in range(7)]
        expired = _ingestion_job(db, sources[0], "running", lease_age="1 hour")
        _ingestion_job(db, sources[1], "running", lease_age="-1 minute")
        leaseless = _ingestion_job(db, sources[2], "running")
        overdue = _ingestion_job(db, sources[3], "pending", available_age="1 hour")
        _ingestion_job(db, sources[4], "pending")
        unclaimable = _ingestion_job(db, sources[5], "pending", terminal_failure=True)
        exhausted = _ingestion_job(db, sources[6], "pending", job_attempt=5)
        _orphan_source, orphan_upload = _source(db, workspace_id, "processing")
        owned_source, _owned_upload = _source(db, workspace_id, "processing")
        _ingestion_job(db, owned_source, "pending")
        _source(db, workspace_id, "failed")
        db.commit()
    live = HostIdentity(boot_id=uuid4(), pid_namespace_inode=4026532001, service_instance_id=uuid4())

    report = _report(guarded_database.database_url, live, monkeypatch, capsys)

    jobs = {row["job_id"]: row["stuck"] for row in report["rows"] if row["machine"] == "ingestion_job"}
    assert jobs == {
        str(expired): "past_deadline",
        str(leaseless): "owner_absent",
        str(overdue): "past_deadline",
        str(unclaimable): "owner_absent",
        str(exhausted): "owner_absent",
    }
    uploads = [
        (row["uploaded_file_id"], row["stuck"])
        for row in report["rows"] if row["machine"] == "uploaded_file"
    ]
    assert uploads == [(str(orphan_upload), "owner_absent")]
