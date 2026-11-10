"""A job thread outlasts a heartbeat or refusal poll that a held row blocks."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import sleep

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models.domain import ResponseJobAttempt, ScientificPreviewAttempt
from app.schemas.response_preview import PreviewChildFailure
from app.workers.attempt_updates import CONTROL_LOCK_TIMEOUT_MS
from app.workers.job_threads import PreviewLoop
from tests.preview_fixtures import _admit
from tests.preview_fixtures import previewable as previewable
from tests.response_fixtures import (
    HOST,
    _queued_jobs,
    response_attempts,
    response_job_loop,
    wait_until,
)
from tests.response_fixtures import responses as responses

pytestmark = pytest.mark.integration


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


def _held_until_finished(started: Event, finish: Event, outcome):
    def body(_claim, **_bounds):
        started.set()
        assert finish.wait(30)
        return outcome

    return body


def test_heartbeat_blocked_by_a_held_attempt_row_is_a_missed_beat(responses, tmp_path):
    client, engine, _, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=1)
    started, finish = Event(), Event()
    body = _held_until_finished(
        started, finish, {"outcome": "failed", "code": "storage_refused"}
    )
    loop = response_job_loop(engine, tmp_path, body, heartbeat_seconds=0.2)
    with ThreadPoolExecutor(max_workers=1) as workers:
        running = workers.submit(loop.run_once)
        try:
            assert started.wait(30)
            (attempt,) = response_attempts(engine)
            with Session(engine) as holder, Session(engine) as observer:
                holder_pid = holder.scalar(text("SELECT pg_backend_pid()"))
                holder.execute(
                    select(ResponseJobAttempt.id)
                    .where(ResponseJobAttempt.id == attempt.id)
                    .with_for_update()
                ).scalar_one()
                wait_until(lambda: _blocks_anyone(observer, holder_pid))
                sleep(CONTROL_LOCK_TIMEOUT_MS / 1000 + 0.5)
                assert not running.done()
                holder.commit()
                freed_at = observer.scalar(text("SELECT clock_timestamp()"))
            wait_until(lambda: response_attempts(engine)[0].heartbeat_at > freed_at)
        finally:
            finish.set()
        assert running.result(timeout=30) is True
    (finished,) = response_attempts(engine)
    assert finished.terminal_reason == "storage_refused"
    assert finished.lease_expires_at > attempt.lease_expires_at
    assert _job(client, attempt.job_id) == ("failed", "storage_refused", 1)


def test_a_held_preview_row_keeps_the_preview_running_and_its_outcome(previewable):
    _admit(previewable)
    started, finish = Event(), Event()
    body = _held_until_finished(
        started, finish, PreviewChildFailure(code="preview_input_limit")
    )
    loop = PreviewLoop(previewable.engine, host=HOST, start_ticks=0, body=body)
    with ThreadPoolExecutor(max_workers=1) as workers:
        running = workers.submit(loop.run_once)
        try:
            assert started.wait(30)
            with Session(previewable.engine) as holder:
                holder.execute(select(ScientificPreviewAttempt.id).with_for_update()).scalar_one()
                sleep(CONTROL_LOCK_TIMEOUT_MS / 1000 + 0.5)
                assert not running.done()
                holder.commit()
        finally:
            finish.set()
        assert running.result(timeout=30) is True
    with Session(previewable.engine) as db:
        preview = db.scalars(select(ScientificPreviewAttempt)).one()
    assert preview.terminal_reason == "preview_input_limit"
    assert preview.exit_confirmed_at is not None and preview.released_at is not None
