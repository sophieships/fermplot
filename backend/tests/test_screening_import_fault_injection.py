"""Real worker and database loss during a complete 384-row screening publication."""

import multiprocessing
from dataclasses import replace
import time
from multiprocessing.connection import Connection
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.attempt_policies import FAMILY_POLICIES
from app.core.digests import ASCII_COMPACT, canonical_digest
from app.models.domain import Experiment, Run, ScreeningImportAttempt, ScreeningImportBatch
from app.services import screening_culture
from app.workers import screening as screening_worker
from app.workers.ingestion import WORKER_FATAL_EXIT_CODE

from tests.screening_fixtures import (
    _commit,
    _counts,
    _culture_csv,
    _mapping,
    _preview,
    _publish,
    _study,
    _wells,
    screening as screening,
)


pytestmark = [pytest.mark.integration, pytest.mark.fault_injection]

_SHORT_LEASE = replace(
    FAMILY_POLICIES["screening"],
    lease_seconds=9,
    heartbeat_seconds=1,
    backoff_base_seconds=0,
    backoff_cap_seconds=0,
)


def _publish_at_row_192(database_url: str, worker_id: str, control: Connection) -> None:
    engine = create_engine(database_url, connect_args={"application_name": worker_id})
    original = screening_culture.write_observations

    def barrier(db, **kwargs):
        original(db, **kwargs)
        if kwargs["row"].row_number == 193:
            db.flush()
            control.send({
                "pid": db.scalar(text("SELECT pg_backend_pid()")),
                "staged_results": db.scalar(text(
                    "SELECT count(*) FROM assay_results a JOIN runs r ON r.id = a.run_id "
                    "WHERE r.experiment_id = :experiment_id"
                ), {"experiment_id": kwargs["batch"].experiment_id}),
            })
            command = control.recv()
            if command == "fail_heartbeat":
                screening_worker.ScreeningImportWorker.renew_lease = Mock(
                    side_effect=SQLAlchemyError("renewal boom")
                )
                command = control.recv()
            assert command == "resume"

    screening_culture.write_observations = barrier
    try:
        with Session(engine) as db:
            try:
                screening_worker.ScreeningImportWorker(
                    db, worker_id=worker_id, policy=_SHORT_LEASE
                ).run_once()
            except OperationalError:
                control.send("connection_lost")
            else:
                control.send("unexpected_publication")
    finally:
        control.close()
        engine.dispose()


@pytest.mark.parametrize("fault", ["process_kill", "database_termination"])
def test_mid_plate_worker_loss_rolls_back_and_retries_once(screening, guarded_database, fault):
    client, engine, catalogue = screening
    wells = _wells(384, 24)
    experiment_id = _study(engine, placements=[f"P1/{well}" for well in wells])
    preview = _preview(
        client, experiment_id, _culture_csv(wells), _mapping(catalogue, plate_format="384")
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["row_count"] == 384
    assert body["problem_total"] == 0
    accepted = _commit(client, body)
    assert accepted.status_code == 202, accepted.text
    batch_id = UUID(body["batch_id"])
    worker_id = f"screening-fault-{uuid4().hex}"
    context = multiprocessing.get_context("spawn")
    control, child_control = context.Pipe()
    child = context.Process(
        target=_publish_at_row_192,
        args=(guarded_database.database_url, worker_id, child_control),
    )
    child.start()
    child_control.close()
    try:
        assert control.poll(60), "Worker did not reach data row 192"
        staged = control.recv()
        assert staged["staged_results"] == 192
        assert dict(_counts(engine, experiment_id)) == dict.fromkeys(
            ("runs", "samples", "results", "acquisitions", "sources", "bindings"), 0
        )
        with Session(engine) as observer:
            batch = observer.get(ScreeningImportBatch, batch_id)
            assert batch.state == "running"
            assert batch.result_manifest is None
            assert batch.result_digest is None

        if fault == "process_kill":
            child.kill()
        else:
            with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
                terminated = connection.scalar(text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE pid = :pid AND application_name = :worker_id "
                    "AND datname = current_database() AND pid <> pg_backend_pid()"
                ), {"pid": staged["pid"], "worker_id": worker_id})
                assert terminated is True
            control.send("resume")
            assert control.poll(30), "Worker did not observe connection loss"
            assert control.recv() == "connection_lost"
        child.join(30)
        assert not child.is_alive()
        assert child.exitcode == (-9 if fault == "process_kill" else 0)

        deadline = time.monotonic() + 30
        while True:
            with Session(engine) as recovery:
                screening_worker.ScreeningImportWorker(recovery).reap_expired_leases()
                state = recovery.get(ScreeningImportBatch, batch_id).state
            if state == "queued":
                break
            assert time.monotonic() < deadline, f"Recovery did not queue the batch: {state}"
            time.sleep(0.1)
        assert dict(_counts(engine, experiment_id)) == dict.fromkeys(
            ("runs", "samples", "results", "acquisitions", "sources", "bindings"), 0
        )
        outcome = _publish(engine)
        assert outcome.state == "published"
        assert _publish(engine) is None
        assert dict(_counts(engine, experiment_id)) == dict.fromkeys(
            ("runs", "samples", "results", "acquisitions", "sources", "bindings"), 384
        )
        with Session(engine) as observer:
            batch = observer.get(ScreeningImportBatch, batch_id)
            manifest = batch.result_manifest
            assert batch.result_digest == outcome.result_digest == canonical_digest(manifest, ASCII_COMPACT)
            attempts = observer.scalars(select(ScreeningImportAttempt).where(
                ScreeningImportAttempt.batch_id == batch_id
            ).order_by(ScreeningImportAttempt.attempt_number)).all()
            assert [attempt.attempt_number for attempt in attempts] == [1, 2]
            assert attempts[0].outcome == ("reclaimed" if fault == "process_kill" else "failed")
            assert attempts[1].outcome == "published"
            assert all(attempt.released_at is not None for attempt in attempts)
            assert attempts[0].token != attempts[1].token
            assert set(observer.scalars(select(Run.data_revision).where(
                Run.experiment_id == experiment_id
            ))) == {1}
            experiment = observer.get(Experiment, experiment_id)
            assert (experiment.record_revision, experiment.context_revision) == (2, 2)
        assert manifest["counts"] == {
            "rows": 384, "runs_created": 384, "runs_affected": 384,
            "samples": 384, "acquisitions": 384, "assay_results": 384,
        }
        assert len(manifest["items"]) == 384
        assert {item["source_row_number"] for item in manifest["items"]} == set(range(2, 386))
        for identity in ("run_id", "sample_id", "acquisition_id", "data_source_id"):
            assert len({item[identity] for item in manifest["items"]}) == 384
        assert len(manifest["run_revisions"]) == 384
        assert {revision["data_revision"] for revision in manifest["run_revisions"]} == {"1"}
    finally:
        if child.is_alive():
            child.kill()
            child.join(30)
        control.close()


def test_heartbeat_failure_stops_live_screening(screening, guarded_database):
    client, engine, catalogue = screening
    wells = _wells(384, 24)
    experiment_id = _study(engine, placements=[f"P1/{well}" for well in wells])
    preview = _preview(
        client, experiment_id, _culture_csv(wells), _mapping(catalogue, plate_format="384")
    )
    assert preview.status_code == 200, preview.text
    assert _commit(client, preview.json()).status_code == 202
    batch_id = UUID(preview.json()["batch_id"])
    context = multiprocessing.get_context("spawn")
    control, child_control = context.Pipe()
    child = context.Process(
        target=_publish_at_row_192,
        args=(guarded_database.database_url, "heartbeat-failure", child_control),
    )
    child.start()
    child_control.close()
    try:
        assert control.poll(60)
        assert control.recv()["staged_results"] == 192
        control.send("fail_heartbeat")
        child.join(30)
        assert child.exitcode == WORKER_FATAL_EXIT_CODE
        assert all(count == 0 for count in _counts(engine, experiment_id).values())
        with Session(engine) as db:
            db.execute(text(
                "UPDATE screening_import_attempts SET lease_expires_at = clock_timestamp() "
                "- interval '1 second' WHERE batch_id = :batch_id"
            ), {"batch_id": batch_id})
            db.commit()
            assert screening_worker.ScreeningImportWorker(db).reap_expired_leases() == 1
        assert _publish(engine).state == "published"
        assert _publish(engine) is None
        assert all(count == 384 for count in _counts(engine, experiment_id).values())
    finally:
        if child.is_alive():
            child.kill()
            child.join(30)
        control.close()
