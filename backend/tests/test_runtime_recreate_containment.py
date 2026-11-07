"""Recovery across a recreated response runtime in a kept PID namespace; run by `make ci-response-containment`."""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.services.scientific_admission import occupied_slot_count
from app.workers import response_control
from app.workers.process_identity import process_start_ticks
from app.workers.response_control import claim_next_attempt
from app.workers.response_watchdog import ResponseWatchdog
from tests.containment_fixtures import _alive, _wait, linux_only as linux_only
from tests.response_containment_fixtures import _attempt, _job, _supervisor, contained as contained
from tests.response_fixtures import clock_after, responses as responses

pytestmark = [pytest.mark.integration, pytest.mark.containment]


def _state(pid: int) -> str:
    stat = Path(f"/proc/{pid}/stat").read_text()
    return stat[stat.rindex(")") + 2]


def _new_runtime() -> tuple[subprocess.Popen, str]:
    instance = str(uuid4())
    watchdog = subprocess.Popen(
        [sys.executable, "-m", "app.workers.response_watchdog"],
        env={**os.environ, "RESPONSE_SERVICE_INSTANCE_ID": instance,
             "RESPONSE_WATCHDOG_INTERVAL_SECONDS": "0.2"},
    )
    return watchdog, instance


def _stop(process: subprocess.Popen) -> None:
    process.terminate()
    process.wait(timeout=30)


def _running_attempt(engine, experiment_id, ready: Path, mode: str):
    supervisor = _supervisor(mode, CONTAINMENT_EXTRACTION_READY_PATH=str(ready))
    assert supervisor.stdout.readline().strip() == "ready"
    _wait(ready.exists)
    attempt = _attempt(engine, experiment_id)
    assert _alive(attempt.supervisor_pid, attempt.supervisor_start_ticks)
    assert _alive(attempt.child_pid, attempt.child_start_ticks)
    return supervisor, attempt


def _kill_attempt(supervisor: subprocess.Popen, attempt) -> None:
    for pid in (supervisor.pid, attempt.child_pid):
        os.kill(pid, signal.SIGKILL)
    supervisor.wait(timeout=10)


def test_a_new_runtime_in_the_kept_namespace_releases_a_killed_runtimes_attempt(
    contained, monkeypatch, tmp_path
):
    client, engine, actor, experiment_id, host = contained
    supervisor, attempt = _running_attempt(
        engine, experiment_id, tmp_path / "extraction-ready", "spin_uncooperative"
    )
    _kill_attempt(supervisor, attempt)
    _wait(lambda: not _alive(attempt.child_pid, attempt.child_start_ticks), timeout=10)
    watchdog, instance = _new_runtime()
    try:
        released = _wait(lambda: (row := _attempt(engine, experiment_id)).released_at and row)
    finally:
        _stop(watchdog)
    assert str(released.service_instance_id) != instance
    assert released.exit_confirmed_at is not None
    assert released.terminal_reason == "supervisor_lost"
    job = _job(engine, experiment_id)
    assert (job.state, job.attempt_count) == ("queued", 1)
    monkeypatch.setattr(response_control, "ACTIVE_LIMIT_PER_WORKSPACE", 1)
    with Session(engine) as db:
        assert occupied_slot_count(db, job.workspace_id) == 0
        second = claim_next_attempt(
            db, host=host, supervisor_pid=os.getpid(), supervisor_start_ticks=process_start_ticks(os.getpid())
        )
        assert second is not None and second.attempt_number == 2


def test_a_second_runtime_leaves_a_live_runtimes_attempt_alone(contained, tmp_path):
    client, engine, actor, experiment_id, host = contained
    supervisor, attempt = _running_attempt(
        engine, experiment_id, tmp_path / "computation-ready", "spin_cooperative"
    )
    watchdog, _ = _new_runtime()
    try:
        time.sleep(5)
        current = _attempt(engine, experiment_id)
        assert current.finished_at is None and current.released_at is None
        assert _alive(attempt.child_pid, attempt.child_start_ticks)
        assert watchdog.poll() is None
    finally:
        _stop(watchdog)
        _kill_attempt(supervisor, attempt)


def test_a_lapsed_lease_under_a_live_supervisor_leaves_its_child_running(contained, tmp_path):
    client, engine, actor, experiment_id, host = contained
    supervisor, attempt = _running_attempt(
        engine, experiment_id, tmp_path / "computation-ready", "spin_cooperative"
    )
    try:
        assert ResponseWatchdog(engine, host=host, now=clock_after(5)).run_once() == 0
        assert _alive(attempt.child_pid, attempt.child_start_ticks)
        current = _attempt(engine, experiment_id)
        assert current.finished_at is None and current.released_at is None
    finally:
        _kill_attempt(supervisor, attempt)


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
