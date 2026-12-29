"""PostgreSQL race coverage for operator retry against an active sibling (#660)."""

from __future__ import annotations

import inspect
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api import ingestion_queue
from app.api.endpoints import ingestion as ingestion_endpoint
from app.models.domain import IngestionJob, Run
from app.services.initiating_authority import host_operator
from app.workers.ingestion import enqueue_reprocess_job
from tests.database_synchronization import wait_for_lock_waiters
from tests.postgres_session_barrier import PostgresSessionBarrier, SessionStep
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    ingest_principal,
    ingest_session,
    keyed,
    seed_failed_source,
)

pytestmark = pytest.mark.integration

_RETRY = inspect.unwrap(ingestion_endpoint.retry_ingestion_job)


def _seed_source_with_two_terminal_jobs():
    """Register a technician and seed one source whose two generations failed retryably."""
    actor = ingest_principal("technician")
    _run_id, source_id, job_ids = seed_failed_source("source_file_missing", "source_file_missing")
    return actor, source_id, job_ids


def _retry(db: Session, principal, job_id: UUID):
    return _RETRY(
        request=SimpleNamespace(),
        response=Response(),
        job_id=str(job_id),
        key=str(uuid4()),
        actor=principal,
        db=db,
    )


def _active_job_ids(engine, source_id: UUID) -> list[UUID]:
    with Session(engine) as db:
        return [
            job.id
            for job in db.query(IngestionJob)
            .filter(
                IngestionJob.data_source_id == source_id,
                IngestionJob.status.in_(("pending", "running")),
            )
            .all()
        ]


def _race_sibling_into(
    monkeypatch: pytest.MonkeyPatch,
    barrier: PostgresSessionBarrier,
    *,
    label: str,
    sibling,
) -> None:
    """Commit the sibling's claim inside the first active-job read of the racer.

    The precondition cannot be the guard: the sibling takes the source's only
    active slot after that read and before the racer commits (#660).
    """
    original = ingestion_queue.active_ingestion_job
    calls = {"count": 0}

    def read_then_let_the_sibling_commit(db, data_source_id, **kwargs):
        result = original(db, data_source_id, **kwargs)
        calls["count"] += 1
        if calls["count"] == 1:
            barrier.step("sibling", label, sibling)
        return result

    monkeypatch.setattr(
        ingestion_queue,
        "active_ingestion_job",
        read_then_let_the_sibling_commit,
    )


@pytest.mark.parametrize("operation", ["retry", "reprocess"])
def test_concurrent_reactivations_name_the_active_generation(guarded_database, client, operation):
    auth = {"Authorization": ingest_session("technician")}
    run_id, source_id, [first_job, second_job] = seed_failed_source(
        "source_file_missing", "source_file_missing"
    )
    second_target = second_job if operation == "retry" else source_id
    engine = create_engine(guarded_database.database_url)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool, Session(engine) as blocker:
            blocker.execute(select(Run.id).where(Run.id == UUID(run_id)).with_for_update())
            retry = pool.submit(
                client.post, f"/api/ingestions/{first_job}/retry", headers=keyed(auth)
            )
            other_kwargs: dict[str, object] = {"headers": keyed(auth)}
            if operation == "reprocess":
                other_kwargs["json"] = {"change_reason": "recalibration"}
            other = pool.submit(
                client.post, f"/api/ingestions/{second_target}/{operation}", **other_kwargs
            )
            wait_for_lock_waiters(blocker, minimum_waiters=2)
            blocker.commit()
            accepted, refused = sorted(
                (retry.result(timeout=30), other.result(timeout=30)),
                key=lambda response: response.status_code,
            )

        assert (accepted.status_code, refused.status_code) == (202, 409), (
            accepted.text,
            refused.text,
        )
        winner_id = accepted.json()["id"]
        assert refused.json()["detail"]["code"] == "ingestion_already_active"
        assert refused.json()["detail"]["job_id"] == winner_id
        assert _active_job_ids(engine, source_id) == [UUID(winner_id)]
    finally:
        engine.dispose()


def test_a_requeue_racing_a_retry_conflicts_instead_of_failing(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    engine = create_engine(guarded_database.database_url)
    try:
        principal, source_id, [retried_id, _spare_id] = _seed_source_with_two_terminal_jobs()
        requeued: dict[str, UUID] = {}
        with PostgresSessionBarrier(
            engine,
            session_names=("racer", "sibling"),
            steps=(SessionStep("sibling", "requeue-during-the-retry"),),
        ) as barrier:

            def requeue_during_retry(sibling: Session):
                job = enqueue_reprocess_job(
                    sibling,
                    host_operator("tester", INGEST_WORKSPACE_ID),
                    data_source_id=str(source_id),
                    actor="sibling-operator",
                )
                sibling.commit()
                requeued["id"] = job.id
                return job.id

            _race_sibling_into(
                monkeypatch,
                barrier,
                label="requeue-during-the-retry",
                sibling=requeue_during_retry,
            )

            with pytest.raises(HTTPException) as conflict:
                _retry(barrier.session("racer"), principal, retried_id)

        assert conflict.value.status_code == 409
        assert conflict.value.detail["code"] == "ingestion_already_active"
        assert conflict.value.detail["job_id"] == str(requeued["id"])
        assert _active_job_ids(engine, source_id) == [requeued["id"]]
    finally:
        engine.dispose()


def test_an_unrelated_integrity_error_is_not_reported_as_an_active_sibling(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    engine = create_engine(guarded_database.database_url)
    try:
        principal, _source_id, [job_id, _spare_id] = _seed_source_with_two_terminal_jobs()

        def raise_unrelated(db, retried_job_id, queued_by):
            raise IntegrityError(
                "INSERT INTO ingestion_jobs ...",
                {},
                Exception("violates foreign key constraint"),
            )

        monkeypatch.setattr(ingestion_endpoint, "operator_retry", raise_unrelated)
        with Session(engine) as db:
            with pytest.raises(IntegrityError):
                _retry(db, principal, job_id)
    finally:
        engine.dispose()
