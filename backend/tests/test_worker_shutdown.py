"""A worker process ends its threads when it is asked to stop and when its startup fails."""

import os
import signal
import subprocess
import sys

import pytest

WORKER_STUBS = """
import threading
from types import SimpleNamespace
from sqlalchemy import create_engine
from app.workers import __main__ as worker

def idle(_target, stopping, **kwargs):
    stopping.wait()

def start_job_threads(stopping, *, recompute_engine):
    thread = threading.Thread(target=idle, args=(None, stopping), name="job")
    thread.start()
    return [thread], []

worker.create_worker_engine = lambda: create_engine("sqlite://")
worker.resolve_upload_storage_dir = lambda: "/nonexistent"
worker.purge_sessions_until_stopped = idle
worker.reservation_sweep = SimpleNamespace(
    sweep_settings=worker.reservation_sweep.sweep_settings, run_until_stopped=idle
)
worker.start_job_threads = start_job_threads
"""

WORKER_PROCESS = WORKER_STUBS + "raise SystemExit(worker.main())"


@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGINT])
def test_a_stop_signal_ends_the_worker_cleanly(signum):
    child = subprocess.Popen(
        [sys.executable, "-c", WORKER_PROCESS], stderr=subprocess.PIPE, text=True
    )
    try:
        assert child.stderr is not None
        for line in child.stderr:
            if "Worker started" in line:
                break
        child.send_signal(signum)
        _, stderr = child.communicate(timeout=20)
    finally:
        child.kill()

    assert child.returncode == 0, stderr
    assert "Worker stopped" in stderr


SIGNAL_DURING_LOG_WRITE = """
import logging, os, signal, sys

class GuardedStream:
    busy = False
    signalled = False

    def write(self, text):
        if self.busy:
            raise RuntimeError("reentrant write")
        self.busy = True
        try:
            if "Worker started" in text and not self.signalled:
                self.signalled = True
                os.kill(os.getpid(), signal.SIGTERM)
                for _ in range(1000):
                    pass
            return sys.__stderr__.write(text)
        finally:
            self.busy = False

    def flush(self):
        sys.__stderr__.flush()

sys.stderr = GuardedStream()
logging.basicConfig(stream=sys.stderr, level=logging.INFO)
"""


def test_a_stop_signal_that_interrupts_a_log_write_still_stops_the_worker():
    child = subprocess.run(
        [sys.executable, "-c", SIGNAL_DURING_LOG_WRITE + WORKER_PROCESS],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )

    assert child.returncode == 0, child.stderr
    assert "Worker stopped" in child.stderr


FAILED_STARTUP = """
from sqlalchemy import event

start = threading.Thread.start

def refuse_upload_storage():
    raise RuntimeError("upload storage refused")

def start_or_refuse(thread):
    if thread.name == REFUSED_THREAD:
        raise RuntimeError("thread refused")
    start(thread)
    print("started", thread.name)

def create_worker_engine():
    engine = create_engine("sqlite://")
    event.listen(engine, "engine_disposed", lambda _engine: print("engine disposed"))
    print("engine created")
    return engine

worker.create_worker_engine = create_worker_engine
threading.Thread.start = start_or_refuse
if REFUSE_UPLOAD_STORAGE:
    worker.resolve_upload_storage_dir = refuse_upload_storage
try:
    worker.main()
finally:
    print("alive", *(thread.name for thread in threading.enumerate()))
"""


def _failed_startup(
    *, refuse_upload_storage: bool = False, refused_thread: str | None = None, **env: str
) -> subprocess.CompletedProcess[str]:
    settings = (
        f"REFUSE_UPLOAD_STORAGE = {refuse_upload_storage}\nREFUSED_THREAD = {refused_thread!r}"
    )
    return subprocess.run(
        [sys.executable, "-c", WORKER_STUBS + settings + FAILED_STARTUP],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
        env={**os.environ, **env},
    )


def test_an_invalid_sweep_setting_ends_the_worker_before_it_starts_anything():
    child = _failed_startup(RESERVATION_SWEEP_INTERVAL_SECONDS="0")

    assert child.returncode == 1, child.stderr
    assert "RESERVATION_SWEEP_INTERVAL_SECONDS" in child.stderr
    assert child.stdout.splitlines() == ["alive MainThread"]


def test_refused_upload_storage_ends_the_worker_before_it_starts_anything():
    child = _failed_startup(refuse_upload_storage=True)

    assert child.returncode == 1, child.stderr
    assert "upload storage refused" in child.stderr
    assert child.stdout.splitlines() == ["alive MainThread"]


@pytest.mark.parametrize(
    ("refused_thread", "started"),
    [
        ("reservation-sweep", ["started session-purge"]),
        ("job", ["started session-purge", "started reservation-sweep"]),
    ],
)
def test_a_thread_that_cannot_start_ends_the_threads_before_it(refused_thread, started):
    child = _failed_startup(refused_thread=refused_thread)

    assert child.returncode == 1, child.stderr
    assert "thread refused" in child.stderr
    assert child.stdout.splitlines() == [
        "engine created",
        *started,
        "engine disposed",
        "alive MainThread",
    ]
