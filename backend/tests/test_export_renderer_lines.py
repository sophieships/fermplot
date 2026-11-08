"""A renderer line the supervisor cannot read fails that attempt and leaves the worker running."""

import logging
import os
import signal
import sys
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import ReportExportAttempt, ReportExportRequest
from app.workers import export_supervisor
from tests.export_control_fixtures import BUILD, HOST
from tests.report_export_fixtures import exports as exports
from tests.report_export_fixtures import register_worker

pytestmark = [pytest.mark.core, pytest.mark.integration]

STUB_RENDERER = "import sys\nsys.stdin.readline()\nprint(sys.argv[1], flush=True)\n"


class _ProcessHandle:
    """A render child handle without pidfd: a pipe that never fires stands in for exit."""

    def __init__(self, pid: int) -> None:
        self.pid = pid
        self.start_ticks = 1
        self.fd, self._writer = os.pipe()

    @classmethod
    def open(cls, pid: int, start_ticks: int | None = None) -> "_ProcessHandle":
        return cls(pid)

    def terminate(self, *, grace_seconds: float, kill_wait_seconds: float) -> None:
        os.kill(self.pid, signal.SIGKILL)

    def close(self) -> None:
        os.close(self.fd)
        os.close(self._writer)


@pytest.fixture
def unconfined_supervisor(exports, monkeypatch, tmp_path):
    """A supervisor that runs its render child as a plain process on any host."""

    @contextmanager
    def guard(temp_root, *, prefix, deadline):
        yield SimpleNamespace(path=tmp_path, deadline=deadline, register=lambda handle: None)

    monkeypatch.setattr(export_supervisor, "process_start_ticks", lambda pid: 1)
    monkeypatch.setattr(export_supervisor, "guard_attempt", guard)
    monkeypatch.setattr(export_supervisor, "ChildHandle", _ProcessHandle)
    monkeypatch.setattr(export_supervisor, "session_members", lambda session_id: [])

    def build(line: str) -> export_supervisor.ExportSupervisor:
        supervisor = export_supervisor.ExportSupervisor(
            exports.engine,
            host=HOST,
            service_instance_id=HOST.service_instance_id,
            renderer_build=BUILD,
            render_command=[sys.executable, "-c", STUB_RENDERER, line],
            temp_root=tmp_path,
            heartbeat_seconds=0.5,
        )
        monkeypatch.setattr(supervisor, "_confine", lambda: None)
        return supervisor

    return build


@pytest.mark.parametrize(
    ("line", "reason"),
    [
        ('{"outcome": "rendered", ', "not JSON"),
        ('{"code": "render_failed"}', "no string outcome"),
        ('{"outcome": ["rendered"]}', "no string outcome"),
    ],
)
def test_an_unreadable_renderer_line_fails_the_attempt_and_the_worker_goes_on(
    exports, unconfined_supervisor, caplog, line, reason
):
    register_worker(exports.engine)
    assert exports.request().status_code == 202
    supervisor = unconfined_supervisor(line)
    with caplog.at_level(logging.WARNING, logger=export_supervisor.__name__):
        assert supervisor.run_once() is True
    with Session(exports.engine) as db:
        request = db.scalars(select(ReportExportRequest)).one()
        attempt = db.scalars(select(ReportExportAttempt)).one()
    assert (request.state, request.failure_code) == ("failed", "render_failed")
    assert attempt.terminal_reason == "render_failed" and attempt.released_at is not None
    assert any(
        reason in record.getMessage() and repr(line.encode()) in record.getMessage()
        for record in caplog.records
    )
    assert supervisor.run_once() is False
