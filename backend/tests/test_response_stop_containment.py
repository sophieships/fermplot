"""Real Linux containment of a runtime stop; run by `make ci-response-containment`.

A real supervisor process receives SIGTERM while its child holds a registered SQL backend.
A skipped native run is not containment evidence.
"""

import signal
from time import monotonic

import pytest

from app.workers.response_runtime import CONSUMER_STOP_SECONDS
from tests.containment_fixtures import _alive, linux_only as linux_only
from tests.response_containment_fixtures import (
    _attempt,
    _job,
    _registered_backend,
    _supervisor,
    contained as contained,
)
from tests.response_fixtures import responses as responses

pytestmark = [pytest.mark.integration, pytest.mark.containment]


def test_sigterm_during_an_attempt_ends_the_child_then_records_worker_stopped(contained):
    _, engine, _, experiment_id, _ = contained
    supervisor = _supervisor("long_sql", CONTAINMENT_PROVE_RELEASE="1", CONTAINMENT_UNTIL_STOPPED="1")
    assert supervisor.stdout.readline().strip() == "ready"
    attempt = _registered_backend(engine, experiment_id)
    stopped = monotonic()
    supervisor.send_signal(signal.SIGTERM)
    assert supervisor.wait(timeout=CONSUMER_STOP_SECONDS) == 0
    assert monotonic() - stopped < CONSUMER_STOP_SECONDS
    assert "backend absent before release" in supervisor.stdout.read()
    assert not _alive(attempt.child_pid, attempt.child_start_ticks)
    attempt = _attempt(engine, experiment_id)
    assert attempt.terminal_reason == "worker_stopped"
    assert attempt.exit_confirmed_at is not None and attempt.released_at is not None
    job = _job(engine, experiment_id)
    assert (job.state, job.failure_code, job.attempt_count) == ("queued", None, 1)
