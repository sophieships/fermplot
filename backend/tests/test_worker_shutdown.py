"""A worker process asked to stop by SIGTERM or SIGINT finishes its threads and exits 0."""

import signal
import subprocess
import sys

import pytest

WORKER_PROCESS = """
import threading, time
from types import SimpleNamespace
from sqlalchemy import create_engine
from app.workers import __main__ as worker

def idle(_target, stopping, **kwargs):
    stopping.wait()

class Ingestion:
    def __init__(self, db, **kwargs):
        pass
    def run_until_stopped(self, should_stop, **kwargs):
        while not should_stop():
            time.sleep(0.05)

def start_job_threads(stopping):
    thread = threading.Thread(target=idle, args=(None, stopping))
    thread.start()
    return [thread], []

worker.create_worker_engine = lambda: create_engine("sqlite://")
worker.resolve_upload_storage_dir = lambda: "/nonexistent"
worker.IngestionWorker = Ingestion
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
            if "Ingestion worker started" in line:
                break
        child.send_signal(signum)
        _, stderr = child.communicate(timeout=20)
    finally:
        child.kill()

    assert child.returncode == 0, stderr
    assert "Ingestion worker stopped" in stderr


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
            if "Ingestion worker started" in text and not self.signalled:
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
    assert "Ingestion worker stopped" in child.stderr
