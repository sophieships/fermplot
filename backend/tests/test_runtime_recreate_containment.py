"""Recovery across a recreated response runtime in a kept PID namespace; run by `make ci-response-containment`."""

import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from app.workers.process_identity import process_start_ticks
from app.workers.response_control import claim_next_attempt
from app.workers.response_watchdog import ResponseWatchdog
from tests.containment_fixtures import _wait, linux_only as linux_only
from tests.response_containment_fixtures import _attempt, _job, contained as contained
from tests.response_fixtures import clock_after, responses as responses

pytestmark = [pytest.mark.integration, pytest.mark.containment]


def _state(pid: int) -> str:
    stat = Path(f"/proc/{pid}/stat").read_text()
    return stat[stat.rindex(")") + 2]


def test_a_zombie_supervisor_counts_as_exited(contained):
    client, engine, actor, experiment_id, host = contained
    zombie = subprocess.Popen([sys.executable, "-c", "pass"])
    try:
        ticks = process_start_ticks(zombie.pid)
        _wait(lambda: _state(zombie.pid) == "Z")
        with Session(engine) as db:
            claim_next_attempt(
                db, host=host, supervisor_pid=zombie.pid, supervisor_start_ticks=ticks, lease_seconds=1
            )
        assert ResponseWatchdog(engine, host=host, now=clock_after(1.5)).run_once() == 1
        attempt = _attempt(engine, experiment_id)
        assert attempt.released_at is not None and attempt.terminal_reason == "supervisor_lost"
        assert _job(engine, experiment_id).state == "queued"
    finally:
        zombie.wait()
