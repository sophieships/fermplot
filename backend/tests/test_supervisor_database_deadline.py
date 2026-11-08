"""Supervisors and their children time a claim by the database's remaining time."""

import io
import json
import os
import subprocess
import sys
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import Session

from app.core import clock
from app.models.domain import ResponseJobAttempt
from app.services import response_preview
from app.workers import preview_supervisor, response_supervisor
from tests.preview_fixtures import _admit
from tests.preview_fixtures import previewable as previewable
from tests.response_fixtures import HOST, _queued_jobs
from tests.response_fixtures import responses as responses

pytestmark = [pytest.mark.core, pytest.mark.integration]

AHEAD = timedelta(hours=1)
WALL_SECONDS = 180

_CHILD = """
import datetime as _dt
import json
import signal
import sys
from time import monotonic


class _Skewed(_dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return super().now(tz) + _dt.timedelta(seconds={skew})


_dt.datetime = _Skewed

import {handshake}
from {module} import main
{report_import}

{handshake}.cap_address_space = lambda _bytes: None
{handshake}.process_start_ticks = lambda _pid: 1


def work(_claim, **options):
    print(json.dumps({{
        "timer": signal.getitimer(signal.ITIMER_REAL)[0],
        "deadline": options["{deadline}"] - monotonic(),
    }}), flush=True)
    return {report}


sys.exit(main(run=work))
"""


class _AheadClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return super().now(tz) + AHEAD


def _supervise(monkeypatch, module, run_once):
    """Run one claim on a host whose clock runs ahead and return the descriptor written."""
    output_read, output_write = os.pipe()
    exit_read, exit_write = os.pipe()
    os.close(output_write)
    process = SimpleNamespace(
        pid=123, stdin=io.BytesIO(), stdout=SimpleNamespace(fileno=lambda: output_read),
        poll=lambda: 0, wait=lambda **_: 0,
    )
    handle = SimpleNamespace(fd=exit_read, pid=123, start_ticks=456, close=lambda: None)
    try:
        with monkeypatch.context() as patch:
            patch.setattr(clock, "datetime", _AheadClock)
            patch.setattr(module.subprocess, "Popen", lambda *_a, **_k: process)
            patch.setattr(module.ChildHandle, "open", lambda *_: handle)
            run_once()
    finally:
        for descriptor in (output_read, exit_read, exit_write):
            os.close(descriptor)
    return process.stdin.getvalue().split(b"\n", 1)[0].decode()


def _child_times(descriptor, *, module, handshake, deadline, skew, report, report_import=""):
    """Run the real child handshake with a skewed clock and return the times it armed."""
    script = _CHILD.format(
        skew=skew.total_seconds(), module=module, handshake=handshake, deadline=deadline,
        report=report, report_import=report_import,
    )
    child = subprocess.run(
        [sys.executable, "-c", script],
        input=descriptor + "\nGO\n",
        capture_output=True,
        text=True,
        timeout=60,
        cwd=Path(__file__).resolve().parents[1],
        env={"DATABASE_URL": "postgresql+psycopg://unused@localhost/unused", **os.environ},
        check=False,
    )
    assert child.returncode == 0, child.stderr
    return json.loads(next(line for line in child.stdout.splitlines() if "timer" in line))


@pytest.mark.parametrize("child_skew", [AHEAD, -AHEAD])
def test_a_response_attempt_runs_for_the_database_remaining_time(
    responses, monkeypatch, tmp_path, child_skew
):
    client, engine, _, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=1)
    monkeypatch.setattr(response_supervisor, "process_start_ticks", lambda _pid: 1)
    supervisor = response_supervisor.ResponseSupervisor(
        engine, host=HOST, consumer=response_supervisor.response_consumer(tmp_path, 1024),
        wall_deadline_seconds=WALL_SECONDS, sql_deadline_seconds=WALL_SECONDS,
        lease_seconds=WALL_SECONDS,
    )

    descriptor = _supervise(monkeypatch, response_supervisor, supervisor.run_once)

    with Session(engine) as db:
        attempt = db.query(ResponseJobAttempt).one()
    assert attempt.terminal_reason == "child_start_failed"
    times = _child_times(
        descriptor, module="app.workers.response_child",
        handshake="app.workers.child_handshake", deadline="wall_deadline_monotonic",
        skew=child_skew, report='{"outcome": "measured"}',
    )
    assert WALL_SECONDS - 30 < times["deadline"] <= WALL_SECONDS
    assert WALL_SECONDS - 30 < times["timer"] <= WALL_SECONDS


@pytest.mark.parametrize("child_skew", [AHEAD, -AHEAD])
def test_a_preview_runs_for_the_database_remaining_time(
    previewable, monkeypatch, tmp_path, child_skew
):
    budget = replace(response_preview._POLICY, wall_deadline_seconds=WALL_SECONDS)
    monkeypatch.setattr(response_preview, "_POLICY", budget)
    _admit(previewable)
    monkeypatch.setattr(preview_supervisor, "process_start_ticks", lambda _pid: 1)
    supervisor = preview_supervisor.PreviewSupervisor(
        previewable.engine, host=HOST, storage_root=tmp_path
    )
    refusals = []
    monkeypatch.setattr(supervisor, "_finalise", lambda _claim, _report, code, *_: refusals.append(code))

    descriptor = _supervise(monkeypatch, preview_supervisor, supervisor.run_once)

    assert refusals == ["preview_internal_error"]
    times = _child_times(
        descriptor, module="app.workers.preview_child", handshake="app.workers.preview_child",
        deadline="deadline_monotonic", skew=child_skew,
        report='PreviewChildFailure(code="preview_cancelled")',
        report_import="from app.schemas.response_preview import PreviewChildFailure",
    )
    assert WALL_SECONDS - 30 < times["deadline"] <= WALL_SECONDS
    assert WALL_SECONDS - 30 < times["timer"] <= WALL_SECONDS
