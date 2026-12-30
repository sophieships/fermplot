"""A worker process ends its threads when it is asked to stop and when its startup fails."""

import os
import signal
import subprocess
import sys

import pytest

WORKER_PROCESS = """
import threading
from types import SimpleNamespace
from sqlalchemy import create_engine
from app.workers import __main__ as worker

def idle(_target, stopping, **kwargs):
    stopping.wait()

def start_job_threads(stopping, *, recompute_engine):
    thread = threading.Thread(target=idle, args=(None, stopping))
    thread.start()
    return [thread], []

worker.create_worker_engine = lambda: create_engine("sqlite://")
worker.resolve_upload_storage_dir = lambda: "/nonexistent"
worker.purge_sessions_until_stopped = idle
worker.reservation_sweep = SimpleNamespace(
    sweep_settings=worker.reservation_sweep.sweep_settings, run_until_stopped=idle
)
worker.start_job_threads = start_job_threads
raise SystemExit(worker.main())
"""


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


RECORDED_WORKER = """
import sys, threading
from sqlalchemy import Engine, event
from app.workers import __main__ as worker

start = threading.Thread.start

def start_or_refuse(thread):
    if thread.name in sys.argv[1:]:
        raise RuntimeError("can't start new thread")
    start(thread)
    print("started", thread.name)

threading.Thread.start = start_or_refuse
event.listen(Engine, "engine_disposed", lambda _engine: print("engine disposed"))
try:
    worker.main()
finally:
    print("alive", *(thread.name for thread in threading.enumerate()))
"""


@pytest.fixture
def failed_startup(tmp_path):
    def run(*refused_threads: str, **settings: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-c", RECORDED_WORKER, *refused_threads],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
            env={
                **os.environ,
                # Nothing listens on port 1, so the real threads run without a database.
                "DATABASE_URL": "postgresql+psycopg://test:test@127.0.0.1:1/test",
                "UPLOAD_STORAGE_DIR": str(tmp_path),
                **settings,
            },
        )

    return run


@pytest.mark.parametrize(
    "setting", ["RESERVATION_SWEEP_INTERVAL_SECONDS", "RESERVATION_SWEEP_AGE_HOURS"]
)
def test_an_invalid_sweep_setting_ends_the_worker_before_a_thread_starts(failed_startup, setting):
    child = failed_startup(**{setting: "0"})

    assert child.returncode == 1, child.stderr
    assert f"{setting} must be greater than zero" in child.stderr
    assert child.stdout.splitlines() == ["alive MainThread"]


@pytest.mark.parametrize("setting", ["JOB_REAPER_INTERVAL_SECONDS", "PREVIEW_JOB_POLL_SECONDS"])
def test_an_invalid_job_setting_ends_the_purge_and_the_sweep(failed_startup, setting):
    child = failed_startup(**{setting: "-1"})

    assert child.returncode == 1, child.stderr
    assert f"{setting} must be greater than zero" in child.stderr
    assert child.stdout.splitlines() == [
        "started session-purge",
        "started reservation-sweep",
        "engine disposed",
        "alive MainThread",
    ]


def test_a_sweep_thread_that_cannot_start_ends_the_purge(failed_startup):
    child = failed_startup("reservation-sweep")

    assert child.returncode == 1, child.stderr
    assert child.stdout.splitlines() == [
        "started session-purge",
        "engine disposed",
        "alive MainThread",
    ]


def test_a_job_thread_that_cannot_start_ends_the_idle_job_loops(failed_startup):
    child = failed_startup("system-recompute", INGESTION_WORKER_POLL_SECONDS="3600")

    assert child.returncode == 1, child.stderr
    events = child.stdout.splitlines()
    assert "started ingestion-jobs" in events
    assert events[-1] == "alive MainThread"
    loops = [name for name in events if name.startswith("started") and name.endswith("-jobs")]
    # One engine per loop, the reaper's and the worker's own.
    assert events.count("engine disposed") == len(loops) + 2
