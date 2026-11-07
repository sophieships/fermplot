"""Real response supervisors, their contained-attempt fixture and row readers for containment tests."""

import os
import subprocess
import sys
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import ResponseJob, ResponseJobAttempt
from app.workers.process_identity import HostIdentity
from app.workers.response_supervisor import CHILD_ADDRESS_SPACE_BYTES
from tests.response_fixtures import _queued_jobs

SUPERVISOR_SCRIPT = """
import os, sys, threading
from pathlib import Path
from uuid import UUID
from app.workers.process_identity import HostIdentity
from app.workers.response_control import control_engine
from app.workers.response_supervisor import ResponseSupervisor, response_consumer
engine = control_engine(os.environ["DATABASE_URL"], "containment-supervisor")
if os.environ.get("CONTAINMENT_PROVE_RELEASE"):
    from sqlalchemy import text
    from app.models.domain import ResponseJobAttempt
    from app.workers import response_supervisor
    original_finalize = response_supervisor.finalize_attempt
    def prove_before_release(db, *, job_id, attempt_id, token, **kwargs):
        attempt = db.get(ResponseJobAttempt, attempt_id)
        assert kwargs["backend_confirmed"] and kwargs["exit_confirmed"]
        assert attempt.backend_pid is not None
        assert db.execute(text("SELECT count(*) FROM pg_stat_activity WHERE pid=:pid AND backend_start=:started AND application_name=:name"),
            {"pid": attempt.backend_pid, "started": attempt.backend_start, "name": attempt.backend_application_name}).scalar_one() == 0
        print("backend absent before release", flush=True)
        return original_finalize(db, job_id=job_id, attempt_id=attempt_id, token=token, **kwargs)
    response_supervisor.finalize_attempt = prove_before_release
supervisor = ResponseSupervisor(
    engine,
    host=HostIdentity.local(UUID(os.environ["RESPONSE_SERVICE_INSTANCE_ID"])),
    consumer=response_consumer(Path(os.environ["UPLOAD_STORAGE_DIR"]), 1024),
    address_space_bytes=int(os.environ["RESPONSE_ADDRESS_SPACE_BYTES"]),
    lease_seconds=int(os.environ["RESPONSE_ATTEMPT_LEASE_SECONDS"]),
    heartbeat_seconds=float(os.environ["RESPONSE_HEARTBEAT_SECONDS"]),
    child_module=os.environ.get("RESPONSE_CHILD_MODULE", "tests.containment_child"),
    sql_deadline_seconds=int(os.environ["RESPONSE_SQL_DEADLINE_SECONDS"]),
    wall_deadline_seconds=int(os.environ["RESPONSE_WALL_DEADLINE_SECONDS"]),
)
print("ready", flush=True)
supervisor.run_once()
print("done", flush=True)
"""


@pytest.fixture
def contained(responses, guarded_database, monkeypatch, tmp_path):
    client, engine, actor, catalogue = responses
    experiment_id = _queued_jobs(client, engine, catalogue, runs=1)
    instance = uuid4()
    host = HostIdentity.local(instance)
    monkeypatch.setenv("RESPONSE_SERVICE_INSTANCE_ID", str(instance))
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    monkeypatch.setenv("RESPONSE_ATTEMPT_LEASE_SECONDS", "3")
    monkeypatch.setenv("RESPONSE_HEARTBEAT_SECONDS", "0.5")
    monkeypatch.setenv("RESPONSE_WALL_DEADLINE_SECONDS", "600")
    monkeypatch.setenv("RESPONSE_SQL_DEADLINE_SECONDS", "300")
    monkeypatch.setenv("RESPONSE_ADDRESS_SPACE_BYTES", str(CHILD_ADDRESS_SPACE_BYTES))
    return client, engine, actor, experiment_id, host


def _supervisor(mode: str, **env) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-c", SUPERVISOR_SCRIPT],
        stdout=subprocess.PIPE,
        text=True,
        bufsize=1,
        env={**os.environ, "CONTAINMENT_CHILD_MODE": mode, **env},
    )


def _attempt(engine, experiment_id):
    with Session(engine) as db:
        return db.execute(
            select(ResponseJobAttempt)
            .join(ResponseJob, ResponseJob.id == ResponseJobAttempt.job_id)
            .where(ResponseJob.experiment_id == experiment_id)
            .order_by(ResponseJobAttempt.attempt_number.desc())
            .limit(1)
        ).scalar_one_or_none()


def _job(engine, experiment_id):
    with Session(engine) as db:
        return db.execute(select(ResponseJob).where(ResponseJob.experiment_id == experiment_id)).scalar_one()


def _kill(process: subprocess.Popen) -> None:
    process.kill()
    process.wait(timeout=10)
