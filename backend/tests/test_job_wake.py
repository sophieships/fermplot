"""A committed enqueue wakes an idle job loop; a rollback wakes nothing; polling covers a lost wake."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from threading import Event, Thread

import pytest
from sqlalchemy import create_engine, make_url, text
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID
from app.services.initiating_authority import host_operator
from app.services.jobs import wake_on_commit
from app.workers.ingestion import INGESTION_JOB_KIND, enqueue_ingestion_job
from app.workers.job_wake import APPLICATION_NAME, JobWake
from tests.ingestion_job_fixtures import (
    _add_timeseries_source,
    _enqueue_timeseries_job,
    _queue_row,
    _write_timeseries,
    ingestion_job_loop,
)
from tests.response_fixtures import started_thread, wait_until

pytestmark = pytest.mark.integration

_KINDS = (INGESTION_JOB_KIND, "probe")


@dataclass(frozen=True)
class Listening:
    """A running listener and the event that stops it and the loops beside it."""

    listener: JobWake
    stopping: Event


def _listener(database_url: str) -> JobWake:
    return JobWake(database_url, _KINDS, retry_seconds=0.05, idle_seconds=0.05)


def _await_connect(listener: JobWake) -> None:
    for kind in _KINDS:
        assert listener.event(kind).wait(30)
        listener.event(kind).clear()


def _stop(stopping: Event, *threads: Thread) -> None:
    stopping.set()
    for thread in threads:
        thread.join(30)
    assert not any(thread.is_alive() for thread in threads)


@pytest.fixture
def listening(guarded_database) -> Iterator[Listening]:
    """Run a connected listener on the test database until the test ends."""
    listener, stopping = _listener(guarded_database.database_url), Event()
    thread = started_thread(listener.run_until_stopped, stopping)
    try:
        _await_connect(listener)
        yield Listening(listener, stopping)
    finally:
        _stop(stopping, thread)


def _idle_ingestion_loop(engine, wake: Event, stopping: Event, *, poll_seconds: float) -> Thread:
    """Start the ingestion loop and return once its first pass has found nothing."""
    loop = ingestion_job_loop(engine)
    claim_pass, passed = loop.run_once, Event()

    def counted_pass() -> bool:
        claimed = claim_pass()
        passed.set()
        return claimed

    loop.run_once = counted_pass  # type: ignore[method-assign]
    thread = started_thread(loop.run_until_stopped, stopping, poll_seconds=poll_seconds, wake=wake)
    assert passed.wait(30)
    return thread


def test_a_committed_upload_wakes_an_idle_ingestion_loop_long_before_its_poll(
    guarded_database, listening: Listening, tmp_path: Path
) -> None:
    url = guarded_database.database_url
    engine = create_engine(url)
    wake = listening.listener.event(INGESTION_JOB_KIND)
    running = _idle_ingestion_loop(engine, wake, listening.stopping, poll_seconds=3600)
    try:
        csv_path = tmp_path / "woken.csv"
        _write_timeseries(csv_path)
        _, _, job_id = _enqueue_timeseries_job(url, csv_path, "woken")

        wait_until(lambda: _queue_row(engine, job_id).state == "succeeded", timeout=30)
    finally:
        _stop(listening.stopping, running)
        engine.dispose()


def test_a_rolled_back_enqueue_wakes_no_loop(
    guarded_database, listening: Listening, tmp_path: Path
) -> None:
    engine = create_engine(guarded_database.database_url)
    csv_path = tmp_path / "rolled-back.csv"
    _write_timeseries(csv_path)
    try:
        with Session(engine) as db:
            run_id, source_id = _add_timeseries_source(db, csv_path, "rolled-back")
            enqueue_ingestion_job(
                db,
                host_operator("tester", LEGACY_QUARANTINE_ID),
                file_path=str(csv_path),
                data_source_id=str(source_id),
                run_id=str(run_id),
                timezone_name="UTC",
                actor="wake-test",
            )
            db.rollback()
        with Session(engine) as db:
            wake_on_commit(db, "probe")
            db.commit()

        assert listening.listener.event("probe").wait(30)
        assert not listening.listener.event(INGESTION_JOB_KIND).is_set()
    finally:
        engine.dispose()


def test_a_loop_whose_listener_cannot_connect_claims_the_upload_at_its_poll(
    guarded_database, tmp_path: Path
) -> None:
    url = guarded_database.database_url
    unreachable = make_url(url).set(host="127.0.0.1", port=1)
    listener, stopping = _listener(unreachable.render_as_string(hide_password=False)), Event()
    listening = started_thread(listener.run_until_stopped, stopping)
    engine = create_engine(url)
    wake = listener.event(INGESTION_JOB_KIND)
    running = _idle_ingestion_loop(engine, wake, stopping, poll_seconds=0.1)
    try:
        csv_path = tmp_path / "polled.csv"
        _write_timeseries(csv_path)
        _, _, job_id = _enqueue_timeseries_job(url, csv_path, "polled")

        wait_until(lambda: _queue_row(engine, job_id).state == "succeeded", timeout=30)
        assert listening.is_alive()
    finally:
        _stop(stopping, running, listening)
        engine.dispose()


def test_a_listener_whose_connection_is_cut_reconnects_and_wakes_again(
    guarded_database, listening: Listening
) -> None:
    engine = create_engine(guarded_database.database_url)
    try:
        with engine.begin() as connection:
            cut = connection.execute(
                text(
                    "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity"
                    " WHERE application_name = :name AND datname = current_database()"
                ),
                {"name": APPLICATION_NAME},
            ).scalar_one()
        assert cut == 1

        _await_connect(listening.listener)
        with Session(engine) as db:
            wake_on_commit(db, "probe")
            db.commit()
        assert listening.listener.event("probe").wait(30)
    finally:
        engine.dispose()
