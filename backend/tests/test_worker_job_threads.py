"""Response and preview jobs run as calls on the worker's threads, and its reaper."""

from dataclasses import replace
from datetime import timedelta
from functools import partial
from threading import Event
from time import sleep
from uuid import UUID

import pytest

from app.core.attempt_policies import FAMILY_POLICIES
from app.kernel.refusals import Refusal
from app.models.domain import Job
from app.services import response_preview
from app.workers import job_queue
from app.workers.job_loop import JobReaper
from app.workers.job_queue import JobRefused, transact
from app.workers.job_watch import WATCH_POLL_SECONDS
from app.workers.preview_control import run_attempt
from tests.preview_fixtures import _admit, _only_preview, _post, preview_job, preview_loop
from tests.preview_fixtures import previewable as previewable
from tests.response_fixtures import (
    _queued_jobs,
    claimed_job,
    computing_job,
    release_claim,
    response_job,
    response_job_loop,
    response_kind,
    settled_moves,
    started_thread,
    wait_until,
)
from tests.response_fixtures import backdate_attempt as backdate_attempt
from tests.response_fixtures import responses as responses
from tests.retained_execution_fixtures import retained_allowance

pytestmark = pytest.mark.integration


def _cancel(client, job_id: UUID, key: str) -> None:
    etag = client.get(f"/api/response-jobs/{job_id}").headers["ETag"]
    cancelled = client.post(
        f"/api/response-jobs/{job_id}/cancel",
        headers={"Idempotency-Key": key, "If-Match": etag},
    )
    assert cancelled.status_code == 200, cancelled.text


def test_a_job_past_its_wall_deadline_fails_deadline_exceeded(responses, tmp_path):
    client, engine, _, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=1)
    loop = response_job_loop(
        engine,
        tmp_path,
        computing_job(engine, Event()),
        kind=response_kind(sql_deadline_seconds=1, wall_deadline_seconds=2),
        exit_process=lambda _code: None,
    )

    assert loop.run_once()

    _, job = response_job(engine)
    assert (job.state, job.error_code, job.attempt_count) == ("failed", "deadline_exceeded", 1)
    assert settled_moves(engine, job.id) == [("failed", "deadline_exceeded")]


def test_the_reaper_leaves_its_own_loops_lapsed_job_and_frees_any_other_for_another_loop(
    responses, backdate_attempt, tmp_path
):
    engine, claimed = claimed_job(responses)
    backdate_attempt(Job, claimed.job_id, timedelta(seconds=claimed.lease_seconds + 1))
    owner = response_job_loop(engine, tmp_path)
    owner.current = claimed.token

    JobReaper(engine, [owner]).run_once()
    assert response_job(engine)[1].state == "running"

    JobReaper(engine, []).run_once()
    assert response_job(engine)[1].state == "queued"
    retained_allowance(engine, tmp_path)
    assert response_job_loop(engine, tmp_path).run_once()

    subject, job = response_job(engine)
    assert (job.state, job.attempt_count) == ("succeeded", 2)
    assert subject.analysis_run_id is not None
    assert settled_moves(engine, job.id) == [("queued", "lease_expired")]


def test_cancelling_a_job_during_computation_ends_it_cancelled(responses, tmp_path):
    client, engine, _, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=1)
    started = Event()
    loop = response_job_loop(
        engine,
        tmp_path,
        computing_job(engine, started),
        kind=response_kind(heartbeat_seconds=0.2),
    )
    running = started_thread(loop.run_once)
    assert started.wait(30)

    _cancel(client, response_job(engine)[1].id, "cancel-running")
    running.join(30)

    assert not running.is_alive()
    subject, job = response_job(engine)
    assert (job.state, subject.analysis_run_id) == ("cancelled", None)
    assert settled_moves(engine, job.id) == [("cancelled", "cancelled")]


def test_a_reaper_leaves_a_cancelled_job_inside_its_lease_to_its_owner(responses):
    client = responses[0]
    engine, claimed = claimed_job(responses)
    _cancel(client, claimed.job_id, "cancel-elsewhere")

    assert transact(engine, job_queue.reap) == 0
    assert response_job(engine)[1].state == "running"

    assert release_claim(engine, claimed, "internal_error") == "cancelled"


def test_a_preview_the_route_admits_is_answered_by_the_preview_thread(previewable, tmp_path):
    loop = preview_loop(previewable.engine, tmp_path)
    stopping = Event()
    running = started_thread(loop.run_until_stopped, stopping, poll_seconds=0.05)
    try:
        response = _post(previewable)
    finally:
        stopping.set()
        running.join(FAMILY_POLICIES["preview"].wall_deadline_seconds)

    assert response.status_code == 200, response.text
    assert response.json()["kind"] == "response_preview"
    assert preview_job(previewable.engine).state == "succeeded"
    assert _only_preview(previewable.engine).payload is None


def test_a_stopping_worker_lets_its_running_preview_finish(previewable, tmp_path):
    engine = previewable.engine
    (job_id,) = _admit(previewable)
    started, stopping = Event(), Event()
    url = engine.url.render_as_string(hide_password=False)
    evaluate = partial(run_attempt, database_url=url, storage_root=tmp_path)

    def body(claim, **bounds):
        started.set()
        assert stopping.wait(30)
        sleep(2 * WATCH_POLL_SECONDS)
        return evaluate(claim, **bounds)

    running = started_thread(
        preview_loop(engine, tmp_path, body).run_until_stopped, stopping, poll_seconds=0.05
    )
    try:
        assert started.wait(30)
    finally:
        stopping.set()
        running.join(FAMILY_POLICIES["preview"].wall_deadline_seconds)

    assert not running.is_alive()
    assert preview_job(engine, job_id).state == "succeeded"
    assert _only_preview(engine).payload is not None


def test_previews_running_past_their_deadline_still_hold_their_preparation_slots(
    previewable, monkeypatch, tmp_path
):
    monkeypatch.setattr(
        response_preview, "_POLICY", replace(FAMILY_POLICIES["preview"], wall_deadline_seconds=1)
    )
    _admit(previewable, count=2)
    finish = Event()
    overdue = [Event(), Event()]

    def body(index, _claim, *, stop, wall_deadline_monotonic):
        stop.wait(1.2)
        overdue[index].set()
        assert finish.wait(30)
        raise JobRefused("preview_deadline_exceeded")

    loops = [preview_loop(previewable.engine, tmp_path, partial(body, index)) for index in range(2)]
    running = [started_thread(loop.run_once) for loop in loops]
    try:
        assert all(event.wait(30) for event in overdue)
        with pytest.raises(Refusal, match="preparation_concurrency_exceeded"):
            _admit(previewable)
    finally:
        finish.set()
        for thread in running:
            thread.join(30)
    assert not any(thread.is_alive() for thread in running)


def test_the_reaper_thread_frees_a_lapsed_job_until_it_is_stopped(responses, backdate_attempt):
    engine, claimed = claimed_job(responses)
    backdate_attempt(Job, claimed.job_id, timedelta(seconds=claimed.lease_seconds + 1))
    stopping = Event()
    running = started_thread(JobReaper(engine, []).run_until_stopped, stopping, 0.05)
    try:
        wait_until(lambda: response_job(engine)[1].state == "queued")
    finally:
        stopping.set()
        running.join(30)

    assert not running.is_alive()
