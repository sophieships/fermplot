"""A response supervisor outlasts a heartbeat that its own attempt row blocks."""

import os
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from time import monotonic, sleep
from types import SimpleNamespace

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.models.domain import ResponseJobAttempt
from app.workers import response_supervisor
from app.workers.attempt_updates import CONTROL_LOCK_TIMEOUT_MS
from app.workers.response_supervisor import ResponseSupervisor, response_consumer
from tests.response_containment_fixtures import _attempt
from tests.response_fixtures import HOST, _queued_jobs, responses as responses

pytestmark = pytest.mark.integration

CHILD_PID, CHILD_TICKS = 123, 456


class _ChildInput:
    def __init__(self) -> None:
        self.go = threading.Event()

    def write(self, data: bytes) -> int:
        if data == b"GO\n":
            self.go.set()
        return len(data)

    def flush(self) -> None:
        pass


@pytest.fixture
def child(monkeypatch):
    output_read, output_write = os.pipe()
    exit_read, exit_write = os.pipe()
    child_input = _ChildInput()
    process = SimpleNamespace(
        pid=CHILD_PID, stdin=child_input, stdout=SimpleNamespace(fileno=lambda: output_read),
        poll=lambda: 0, wait=lambda **_: 0,
    )
    handle = SimpleNamespace(fd=exit_read, pid=CHILD_PID, start_ticks=CHILD_TICKS, close=lambda: None)
    monkeypatch.setattr(response_supervisor.subprocess, "Popen", lambda *_, **__: process)
    monkeypatch.setattr(response_supervisor.ChildHandle, "open", lambda *_: handle)
    monkeypatch.setattr(response_supervisor, "process_start_ticks", lambda _pid: 1)
    os.write(output_write, b'{"pid":%d,"start_ticks":%d}\n' % (CHILD_PID, CHILD_TICKS))
    try:
        yield child_input.go, output_write
    finally:
        for descriptor in (output_read, output_write, exit_read, exit_write):
            os.close(descriptor)


@pytest.fixture
def queued(responses, child, tmp_path):
    client, engine, _, catalogue = responses
    experiment_id = _queued_jobs(client, engine, catalogue, runs=1)
    supervisor = ResponseSupervisor(
        engine, host=HOST, consumer=response_consumer(tmp_path, 1024), heartbeat_seconds=0.2
    )
    return client, engine, experiment_id, supervisor, child


def _until(condition, supervised: Future) -> None:
    deadline = monotonic() + 10
    while not condition():
        if supervised.done():
            supervised.result()
        assert monotonic() < deadline
        sleep(0.05)


def _blocks_anyone(observer: Session, holder: int) -> bool:
    blocked = observer.scalar(
        text("SELECT count(*) FROM pg_stat_activity WHERE :pid = ANY(pg_blocking_pids(pid))"),
        {"pid": holder},
    )
    observer.rollback()
    return blocked > 0


def _job(client, job_id) -> tuple:
    job = client.get(f"/api/response-jobs/{job_id}").json()
    return job["state"], job["failure_code"], job["attempt_count"]


def test_heartbeat_blocked_by_a_held_attempt_row_is_a_missed_beat(queued):
    client, engine, experiment_id, supervisor, (go, child_output) = queued
    with ThreadPoolExecutor(max_workers=1) as workers:
        supervised = workers.submit(supervisor.run_once)
        _until(go.is_set, supervised)
        attempt = _attempt(engine, experiment_id)
        with Session(engine) as publication, Session(engine) as observer:
            holder = publication.scalar(text("SELECT pg_backend_pid()"))
            publication.execute(
                select(ResponseJobAttempt.id)
                .where(ResponseJobAttempt.id == attempt.id)
                .with_for_update()
            ).scalar_one()
            _until(lambda: _blocks_anyone(observer, holder), supervised)
            sleep(CONTROL_LOCK_TIMEOUT_MS / 1000 + 0.5)
            publication.commit()
            freed_at = observer.scalar(text("SELECT clock_timestamp()"))
        _until(lambda: _attempt(engine, experiment_id).heartbeat_at > freed_at, supervised)
        os.write(child_output, b'{"outcome":"failed","code":"storage_refused"}\n')
        assert supervised.result(timeout=30) is True
    finished = _attempt(engine, experiment_id)
    assert finished.terminal_reason == "storage_refused"
    assert finished.lease_expires_at > attempt.lease_expires_at
    assert _job(client, attempt.job_id) == ("failed", "storage_refused", 1)


def test_any_other_heartbeat_error_ends_the_supervisor_after_finalising(queued, monkeypatch):
    client, engine, experiment_id, supervisor, _ = queued
    monkeypatch.setattr(
        response_supervisor, "heartbeat_attempt", lambda db, _claimed: db.execute(text("SELECT 1/0"))
    )
    with pytest.raises(DBAPIError):
        supervisor.run_once()
    attempt = _attempt(engine, experiment_id)
    assert attempt.terminal_reason == "supervisor_lost"
    assert attempt.released_at is not None
    assert _job(client, attempt.job_id) == ("queued", None, 1)
