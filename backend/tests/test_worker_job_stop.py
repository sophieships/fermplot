"""Stopping the worker during a response job records worker_stopped and requeues the job."""

from threading import Event

import pytest

from tests.response_fixtures import (
    _queued_jobs,
    computing_job,
    response_attempts,
    response_job,
    response_job_loop,
    started_thread,
)
from tests.response_fixtures import responses as responses

pytestmark = [pytest.mark.core, pytest.mark.integration]


def test_stopping_the_worker_during_a_job_requeues_it_as_worker_stopped(responses, tmp_path):
    client, engine, _, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=1)
    started, stopping = Event(), Event()
    loop = response_job_loop(engine, tmp_path, computing_job(engine, started))
    running = started_thread(loop.run_until_stopped, stopping, poll_seconds=0.05)
    assert started.wait(30)

    stopping.set()
    running.join(30)

    assert not running.is_alive()
    (attempt,) = response_attempts(engine)
    assert attempt.terminal_reason == "worker_stopped"
    assert attempt.exit_confirmed_at is not None and attempt.released_at is not None
    job = response_job(engine)
    assert (job.state, job.failure_code, job.attempt_count) == ("queued", None, 1)
