"""The stuck-state report lists rows past their deadline or without an owner and changes nothing."""

import json
import sys
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from app.db import stuck_states
from app.models.domain import (
    Job,
    RetainedStorageCapacity,
    ScientificStorageReservation,
    StagedSourceFile,
)
from app.services.initiating_authority import host_operator
from app.services.jobs import NewJob, enqueue_unreceipted
from app.workers import job_queue
from app.workers.ingestion import INGESTION_KIND
from tests.ingestion_job_fixtures import expire_ingestion_lease
from tests.response_fixtures import _queued_jobs, claim_response
from tests.response_fixtures import responses as responses

pytestmark = [pytest.mark.core, pytest.mark.integration]


def _reservation_aged(engine, workspace_id, age):
    with Session(engine) as db:
        capacity = db.get(RetainedStorageCapacity, 1)
        if capacity is None:
            capacity = RetainedStorageCapacity(
                id=1,
                volume_device=1,
                minimum_free_bytes=0,
                reserved_bytes=0,
                measurement_digest="0" * 64,
            )
            db.add(capacity)
        request_id = uuid4()
        reservation = ScientificStorageReservation(
            workspace_id=workspace_id,
            request_id=request_id,
            attempt_id=request_id,
            purpose="upload",
            byte_ceiling=100,
            remaining_bytes=100,
            created_at=func.now() - age,
        )
        db.add(reservation)
        capacity.reserved_bytes += 100
        db.commit()
        return reservation.id


def _staged_against(engine, workspace_id, reservation_id):
    with Session(engine) as db:
        db.add(
            StagedSourceFile(
                id=uuid4(),
                workspace_id=workspace_id,
                reservation_id=reservation_id,
                original_name="staged.csv",
                file_path=f"{uuid4()}_staged",
                size_bytes=100,
                sha256="0" * 64,
                media_type="text/csv",
                staged_by="tester",
                expires_at=func.now() + timedelta(days=5),
            )
        )
        db.commit()


def _snapshot(engine):
    with Session(engine) as db:
        rows = [
            db.execute(select(*columns)).all()
            for columns in (
                (Job.id, Job.state, Job.control_revision, Job.lease_expires_at, Job.finished_at),
                (
                    ScientificStorageReservation.id,
                    ScientificStorageReservation.state,
                    ScientificStorageReservation.remaining_bytes,
                ),
                (RetainedStorageCapacity.id, RetainedStorageCapacity.reserved_bytes),
            )
        ]
    return [sorted(map(tuple, table)) for table in rows]


def _report(database_url, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setattr(sys, "argv", ["stuck_states"])
    assert stuck_states.main() == 0
    return json.loads(capsys.readouterr().out)


def test_report_lists_an_overdue_reservation_and_leaves_a_claim_inside_its_bounds(
    responses, guarded_database, monkeypatch, capsys
):
    client, engine, actor, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=1)
    assert claim_response(engine) is not None
    workspace_id = actor.active_workspace.id
    overdue = _reservation_aged(engine, workspace_id, timedelta(days=2))
    _reservation_aged(engine, workspace_id, timedelta(0))
    _staged_against(
        engine, workspace_id, _reservation_aged(engine, workspace_id, timedelta(days=2))
    )
    before = _snapshot(engine)

    report = _report(guarded_database.database_url, monkeypatch, capsys)

    reservations = [row for row in report["rows"] if row["machine"] == "storage_reservation"]
    assert [(row["reservation_id"], row["stuck"]) for row in reservations] == [
        (str(overdue), "past_deadline")
    ]
    assert report["counts"] == {
        "storage_reservation": 1,
        "corpus_load": 0,
        "ingestion_job": 0,
        "uploaded_file": 0,
        "job": 0,
        "preparation_admission": 0,
    }
    assert _snapshot(engine) == before


def _source(db, workspace_id, upload_status=None):
    upload_id = None
    if upload_status is not None:
        upload_id = db.execute(
            text(
                "INSERT INTO uploaded_files (workspace_id, filename, file_size, status) "
                "VALUES (:workspace, 'stuck.csv', 1, :status) RETURNING id"
            ),
            {"workspace": workspace_id, "status": upload_status},
        ).scalar_one()
    run_id = db.execute(
        text(
            "INSERT INTO runs (workspace_id, name, status) VALUES (:workspace, 'stuck', 'draft') "
            "RETURNING id"
        ),
        {"workspace": workspace_id},
    ).scalar_one()
    return db.execute(
        text(
            "INSERT INTO data_sources (workspace_id, run_id, uploaded_file_id, source_type) "
            "VALUES (:workspace, :run, :upload, 'csv') RETURNING id"
        ),
        {"workspace": workspace_id, "run": run_id, "upload": upload_id},
    ).scalar_one(), upload_id


def _generation(db, source_id, status, *, age="0"):
    return db.execute(
        text(
            "INSERT INTO ingestion_jobs (data_source_id, status, updated_at) "
            "VALUES (:source, :status, now() - CAST(:age AS interval)) RETURNING id"
        ),
        {"source": source_id, "status": status, "age": age},
    ).scalar_one()


def test_report_lists_ingestion_work_and_uploads_that_no_owner_will_move(
    responses, guarded_database, monkeypatch, capsys
):
    _client, engine, actor, _catalogue = responses
    workspace_id = actor.active_workspace.id
    operator = host_operator("stuck-test", workspace_id)
    with Session(engine) as db:
        sources = [_source(db, workspace_id)[0] for _ in range(4)]
        lapsed = _generation(db, sources[0], "pending")
        enqueue_unreceipted(db, operator, NewJob(kind="ingestion", max_attempts=5, id=lapsed))
        unclaimed = _generation(db, sources[1], "pending")
        enqueue_unreceipted(db, operator, NewJob(kind="ingestion", max_attempts=5, id=unclaimed))
        abandoned = _generation(db, sources[2], "running", age="1 hour")
        _generation(db, sources[3], "running")
        _orphan_source, orphan_upload = _source(db, workspace_id, "processing")
        owned_source, _owned_upload = _source(db, workspace_id, "processing")
        _generation(db, owned_source, "pending")
        _source(db, workspace_id, "failed")
        db.commit()
        claim = job_queue.claim(db, INGESTION_KIND, owner="stuck-test")
        db.execute(
            update(Job).where(Job.id == unclaimed).values(run_after=func.now() - timedelta(hours=1))
        )
        db.commit()
        assert claim is not None and claim.job_id == lapsed
    expire_ingestion_lease(guarded_database, lapsed)
    report = _report(guarded_database.database_url, monkeypatch, capsys)

    generations = {
        row["job_id"]: row["stuck"] for row in report["rows"] if row["machine"] == "ingestion_job"
    }
    assert generations == {str(abandoned): "owner_absent"}
    jobs = {
        (row["job_id"], row["kind"]): row["stuck"]
        for row in report["rows"]
        if row["machine"] == "job"
    }
    assert jobs == {
        (str(lapsed), "ingestion"): "past_deadline",
        (str(unclaimed), "ingestion"): "owner_absent",
    }
    uploads = [
        (row["uploaded_file_id"], row["stuck"])
        for row in report["rows"]
        if row["machine"] == "uploaded_file"
    ]
    assert uploads == [(str(orphan_upload), "owner_absent")]
