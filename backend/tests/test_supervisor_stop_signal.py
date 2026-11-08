"""A stop request during an attempt ends it as worker_stopped and requeues its job."""

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from tests.response_containment_fixtures import _attempt, _job, _until, queued as queued
from tests.response_fixtures import responses as responses

pytestmark = [pytest.mark.core, pytest.mark.integration]


def test_a_stop_during_an_attempt_records_worker_stopped_and_requeues_after_exit(queued):
    _, engine, experiment_id, supervisor, (go, _) = queued
    stopping = threading.Event()
    with ThreadPoolExecutor(max_workers=1) as workers:
        supervised = workers.submit(supervisor.run_until_stopped, stopping, poll_seconds=0.1)
        _until(go.is_set, supervised)
        stopping.set()
        supervised.result(timeout=10)
    attempt = _attempt(engine, experiment_id)
    assert attempt.terminal_reason == "worker_stopped"
    assert attempt.exit_confirmed_at is not None and attempt.released_at is not None
    job = _job(engine, experiment_id)
    assert (job.state, job.failure_code, job.attempt_count) == ("queued", None, 1)
