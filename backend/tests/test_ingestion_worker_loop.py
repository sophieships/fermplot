"""The worker's job loop runs an ingestion claim to publication, release and retry."""

from __future__ import annotations

import time
from pathlib import Path
from unittest.mock import Mock
from uuid import UUID

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.models.domain import Run
from app.services.ingestion_pipeline import IngestionPipeline
from app.workers import job_queue
from app.workers.ingestion import INGESTION_KIND
from tests.ingestion_job_fixtures import (
    _enqueue_timeseries_job,
    _generation_counts,
    _job_row,
    _queue_row,
    _write_timeseries,
    expire_ingestion_lease,
    ingestion_job_loop,
    make_ingestion_job_due,
    set_ingestion_job_attempts,
)

pytestmark = pytest.mark.integration


def test_the_job_loop_runs_a_queued_generation_to_publication(
    guarded_database,
    tmp_path: Path,
) -> None:
    csv_path = tmp_path / "loop.csv"
    _write_timeseries(csv_path)
    run_id, _, job_id = _enqueue_timeseries_job(guarded_database.database_url, csv_path, "loop")
    engine = create_engine(guarded_database.database_url)
    try:
        loop = ingestion_job_loop(engine)

        assert loop.run_once() is True
        assert loop.run_once() is False

        assert _job_row(engine, job_id).status == "completed"
        published = _queue_row(engine, job_id)
        assert (published.state, published.attempt_count, published.lease_token) == (
            "succeeded",
            1,
            None,
        )
        with Session(engine) as db:
            assert _generation_counts(db, job_id) == (4, 4, 4)
            assert db.get_one(Run, run_id).data_revision == 1
    finally:
        engine.dispose()


def test_the_job_loop_frees_a_claim_whose_publication_raised_and_runs_the_retry(
    guarded_database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    csv_path = tmp_path / "publication-raised.csv"
    _write_timeseries(csv_path)
    run_id, _, job_id = _enqueue_timeseries_job(
        guarded_database.database_url, csv_path, "publication-raised"
    )
    engine = create_engine(guarded_database.database_url)
    try:
        loop = ingestion_job_loop(engine)
        with monkeypatch.context() as patched:
            patched.setattr(job_queue, "finish", Mock(side_effect=RuntimeError("publication boom")))
            assert loop.run_once() is True

        freed = _queue_row(engine, job_id)
        assert (freed.state, freed.attempt_count, freed.lease_owner, freed.lease_token) == (
            "queued",
            1,
            None,
            None,
        )
        waiting = _job_row(engine, job_id)
        assert (waiting.status, waiting.failure_kind) == ("pending", "transient")
        with Session(engine) as db:
            assert _generation_counts(db, job_id) == (0, 0, 0)

        make_ingestion_job_due(engine, job_id)
        assert loop.run_once() is True

        assert _job_row(engine, job_id).status == "completed"
        retried = _queue_row(engine, job_id)
        assert (retried.state, retried.attempt_count) == ("succeeded", 2)
        with Session(engine) as db:
            assert _generation_counts(db, job_id) == (4, 4, 4)
            assert db.get_one(Run, run_id).data_revision == 1
    finally:
        engine.dispose()


def test_a_heartbeat_during_publication_leaves_the_worker_running(
    guarded_database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Publication holds the job row from `finish` to its commit, longer here than the
    heartbeat's lock bound; the beats in between skip, and the attempt publishes."""
    csv_path = tmp_path / "beat-during-publication.csv"
    _write_timeseries(csv_path)
    run_id, _, job_id = _enqueue_timeseries_job(
        guarded_database.database_url, csv_path, "beat-during-publication"
    )
    finish = job_queue.finish

    def slow_finish(*args, **kwargs):
        finished = finish(*args, **kwargs)
        time.sleep(4)
        return finished

    exits: list[int] = []
    engine = create_engine(guarded_database.database_url)
    try:
        loop = ingestion_job_loop(engine, lease_seconds=3, exit_process=exits.append)
        monkeypatch.setattr(job_queue, "finish", slow_finish)

        assert loop.run_once() is True

        assert exits == []
        assert _queue_row(engine, job_id).state == "succeeded"
        with Session(engine) as db:
            assert _generation_counts(db, job_id) == (4, 4, 4)
            assert db.get_one(Run, run_id).data_revision == 1
    finally:
        engine.dispose()


def _queued_wait(engine, job_id: UUID) -> tuple[str, int, float]:
    """The job's state, attempt count and seconds until it may be claimed again."""
    with engine.connect() as connection:
        state, attempt_count, wait = connection.execute(
            text(
                "SELECT state, attempt_count,"
                " extract(epoch FROM run_after - statement_timestamp())"
                " FROM jobs WHERE id = :id"
            ),
            {"id": job_id},
        ).one()
    return state, attempt_count, float(wait)


# Ingestion waits 1 s after its first attempt, doubling to 300 s: 4 s after the third,
# and 300 s rather than 512 s after the tenth.
_CAPPED_WAITS = [(2, 4), (9, 300)]


@pytest.mark.parametrize(("attempts_made", "wait_seconds"), _CAPPED_WAITS)
def test_the_job_loop_requeues_a_failed_attempt_with_a_capped_exponential_wait(
    guarded_database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    attempts_made: int,
    wait_seconds: int,
) -> None:
    csv_path = tmp_path / "backoff.csv"
    _write_timeseries(csv_path)
    _, _, job_id = _enqueue_timeseries_job(guarded_database.database_url, csv_path, "backoff")
    set_ingestion_job_attempts(guarded_database, job_id, made=attempts_made, limit=12)
    monkeypatch.setattr(IngestionPipeline, "run", Mock(side_effect=RuntimeError("attempt boom")))
    engine = create_engine(guarded_database.database_url)
    try:
        assert ingestion_job_loop(engine).run_once() is True

        state, attempt_count, wait = _queued_wait(engine, job_id)
        assert (state, attempt_count) == ("queued", attempts_made + 1)
        assert wait_seconds - 3 < wait <= wait_seconds
    finally:
        engine.dispose()


@pytest.mark.parametrize(("attempts_made", "wait_seconds"), _CAPPED_WAITS)
def test_the_reaper_requeues_a_lapsed_claim_with_a_capped_exponential_wait(
    guarded_database,
    tmp_path: Path,
    attempts_made: int,
    wait_seconds: int,
) -> None:
    csv_path = tmp_path / "reaped-backoff.csv"
    _write_timeseries(csv_path)
    _, _, job_id = _enqueue_timeseries_job(
        guarded_database.database_url, csv_path, "reaped-backoff"
    )
    set_ingestion_job_attempts(guarded_database, job_id, made=attempts_made, limit=12)
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            assert job_queue.claim(db, INGESTION_KIND, owner="lapsed-worker") is not None
            db.commit()
        expire_ingestion_lease(guarded_database, job_id)
        with Session(engine) as db:
            assert job_queue.reap(db) == 1
            db.commit()

        state, attempt_count, wait = _queued_wait(engine, job_id)
        assert (state, attempt_count) == ("queued", attempts_made + 1)
        assert wait_seconds - 3 < wait <= wait_seconds
        assert _job_row(engine, job_id).failure_kind == "expired_lease"
    finally:
        engine.dispose()
