"""A worker process whose background thread dies exits with code 70, so compose restarts it."""

import subprocess
import sys

import pytest

from app.workers.thread_death import WORKER_FATAL_EXIT_CODE

pytestmark = [pytest.mark.core]

INGESTION_PROCESS = """
import sys, time
from types import SimpleNamespace
from sqlalchemy import create_engine
from app.workers import __main__ as worker

def boom(*args, **kwargs):
    raise RuntimeError("thread body failed")

def idle(*args, **kwargs):
    args[1].wait()

class Screening:
    def __init__(self, db):
        pass
    def run_until_stopped(self, stopping, poll_seconds):
        (boom if sys.argv[1] == "screening" else stopping.wait)()

class Ingestion:
    def __init__(self, db, **kwargs):
        pass
    def run_until_stopped(self, should_stop, **kwargs):
        while not should_stop():
            time.sleep(0.05)

worker.create_worker_engine = lambda: create_engine("sqlite://")
worker.resolve_upload_storage_dir = lambda: "/nonexistent"
worker.ScreeningImportWorker = Screening
worker.IngestionWorker = Ingestion
worker.purge_sessions_until_stopped = boom if sys.argv[1] == "purge" else idle
worker.reservation_sweep = SimpleNamespace(
    sweep_settings=worker.reservation_sweep.sweep_settings,
    run_until_stopped=boom if sys.argv[1] == "sweep" else idle,
)
worker.main()
"""

EXPORT_PROCESS = """
import threading
from types import SimpleNamespace
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from app.workers import export_runtime

beats = iter([OperationalError("SELECT 1", {}, Exception("connection reset"))])

def heartbeat_worker(db, instance):
    failure = next(beats, RuntimeError("heartbeat body failed"))
    raise failure

supervisor = SimpleNamespace(
    probe=lambda: {"ok": True, "sandbox": {"seccompRenderers": True}, "network": "none",
                   "browser": "stub"},
    service_instance_id="instance", host=None, renderer_build="b", heartbeat_seconds=0.05,
    run_until_stopped=lambda stopping, poll_seconds: stopping.wait(),
)
export_runtime.build_supervisor = lambda: (
    supervisor, {"profile": "p"}, 1.0, create_engine("sqlite://")
)
export_runtime.register_worker = lambda db, **kwargs: None
export_runtime.heartbeat_worker = heartbeat_worker
export_runtime.main()
"""


def _run(script: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-c", script, *args], capture_output=True, text=True, timeout=20
    )


@pytest.mark.parametrize("thread", ["screening", "purge", "sweep"])
def test_a_dead_ingestion_worker_thread_ends_the_process(thread):
    child = _run(INGESTION_PROCESS, thread)
    assert child.returncode == WORKER_FATAL_EXIT_CODE, child.stderr
    assert "thread body failed" in child.stderr


def test_the_export_heartbeat_survives_a_database_error_and_ends_the_process_on_any_other():
    child = _run(EXPORT_PROCESS)
    assert child.returncode == WORKER_FATAL_EXIT_CODE, child.stderr
    assert "connection reset" in child.stderr
    assert "heartbeat body failed" in child.stderr
