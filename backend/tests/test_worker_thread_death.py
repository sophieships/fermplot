"""A worker process whose background thread dies exits with code 70, so compose restarts it."""

import subprocess
import sys

import pytest

from app.workers.thread_death import WORKER_FATAL_EXIT_CODE

pytestmark = [pytest.mark.core]

INGESTION_PROCESS = """
import sys, threading, time
from types import SimpleNamespace
from sqlalchemy import create_engine
from app.workers import __main__ as worker

def boom(*args, **kwargs):
    raise RuntimeError("thread body failed")

def idle(*args, **kwargs):
    args[1].wait()

class Ingestion:
    def __init__(self, db, **kwargs):
        pass
    def run_until_stopped(self, should_stop, **kwargs):
        while not should_stop():
            time.sleep(0.05)

worker.create_worker_engine = lambda: create_engine("sqlite://")
worker.resolve_upload_storage_dir = lambda: "/nonexistent"
worker.IngestionWorker = Ingestion
worker.purge_sessions_until_stopped = boom if sys.argv[1] == "purge" else idle
worker.reservation_sweep = SimpleNamespace(
    sweep_settings=worker.reservation_sweep.sweep_settings,
    run_until_stopped=boom if sys.argv[1] == "sweep" else idle,
)

def start_job_threads(stopping):
    thread = threading.Thread(target=boom if sys.argv[1] == "jobs" else idle, args=(None, stopping))
    thread.start()
    return [thread], []

worker.start_job_threads = start_job_threads
worker.main()
"""


def _run(script: str, *args: str) -> subprocess.CompletedProcess:
    # The child imports the whole worker app, which took over 20 s on a loaded CI runner.
    return subprocess.run(
        [sys.executable, "-c", script, *args],
        capture_output=True,
        check=False,
        text=True,
        timeout=120,
    )


@pytest.mark.parametrize("thread", ["purge", "sweep", "jobs"])
def test_a_dead_ingestion_worker_thread_ends_the_process(thread):
    child = _run(INGESTION_PROCESS, thread)
    assert child.returncode == WORKER_FATAL_EXIT_CODE, child.stderr
    assert "thread body failed" in child.stderr
