"""Real Linux process containment of response attempts; run by `make ci-response-containment`.

Every case spawns a real supervisor process driving the scripted child through the
production handshake, pidfd, heartbeat, watchdog and fence paths. A skipped native run
is not containment evidence.
"""

import os
import subprocess
import sys
import time
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import ExperimentResponseResult, ResponseJob, ResponseJobAttempt
from app.services import scientific_admission
from app.services.audit_context import AuditContext
from app.services.command_receipts import CommandContext, CommandRequest
from app.services.response_jobs import cancel_job
from app.services.retained_storage import RetainedStorageError, reserve_retained_upload
from app.models.domain import RetainedStorageCapacity
from app.workers.process_identity import (
    ChildHandle,
    HostIdentity,
    process_start_ticks,
)
from app.workers.response_control import claim_next_attempt, finalize_attempt
from app.workers.response_supervisor import CHILD_ADDRESS_SPACE_BYTES
from app.workers.response_watchdog import ResponseWatchdog
from tests.response_fixtures import _queued_jobs, clock_after, responses as responses
from tests.containment_fixtures import _alive, _wait, linux_only as linux_only

pytestmark = [pytest.mark.integration, pytest.mark.containment]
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


def test_parent_loss_before_go_leaves_no_orphan_and_the_watchdog_requeues(contained):
    client, engine, actor, experiment_id, host = contained
    supervisor = _supervisor("spin_cooperative", CONTAINMENT_IDENTITY_DELAY_SECONDS="4")
    assert supervisor.stdout.readline().strip() == "ready"
    attempt = _wait(lambda: _attempt(engine, experiment_id))
    assert attempt.child_pid is None
    def children():
        return subprocess.run(["pgrep", "-f", " -m tests.containment_child$"], capture_output=True, text=True).stdout.strip()
    child_pid = int(_wait(children))
    handle = ChildHandle.open(child_pid)
    assert handle is not None
    try:
        _kill(supervisor)
        assert handle.wait_exit(10)
        _wait(lambda: not children(), timeout=5)
        assert _attempt(engine, experiment_id).child_pid is None
    finally:
        handle.close()
    assert ResponseWatchdog(engine, host=host, now=clock_after(3.5)).run_once() == 1
    attempt = _attempt(engine, experiment_id)
    assert attempt.released_at is not None and attempt.terminal_reason == "supervisor_lost"
    assert _job(engine, experiment_id).state == "queued"


def test_parent_loss_after_extraction_is_recovered_by_pidfd_termination_and_slot_retention(contained, monkeypatch, tmp_path):
    client, engine, actor, experiment_id, host = contained
    extraction_ready = tmp_path / "extraction-ready"
    supervisor = _supervisor("spin_uncooperative", CONTAINMENT_EXTRACTION_READY_PATH=str(extraction_ready))
    assert supervisor.stdout.readline().strip() == "ready"
    _wait(extraction_ready.exists)
    attempt = _attempt(engine, experiment_id)
    assert attempt.child_pid is not None and attempt.backend_pid is None
    pid, ticks = attempt.child_pid, attempt.child_start_ticks
    assert _alive(pid, ticks)
    _kill(supervisor)
    time.sleep(1)
    assert _alive(pid, ticks)
    monkeypatch.setattr(scientific_admission, "ACTIVE_LIMIT_PER_WORKSPACE", 1)
    with Session(engine) as db:
        assert claim_next_attempt(db, host=host, supervisor_pid=os.getpid(), supervisor_start_ticks=process_start_ticks(os.getpid())) is None
    assert ResponseWatchdog(engine, host=host, now=clock_after(3.5)).run_once() == 1
    assert not _alive(pid, ticks)
    attempt = _attempt(engine, experiment_id)
    assert attempt.exit_confirmed_at is not None and attempt.released_at is not None
    assert attempt.terminal_reason == "supervisor_lost"
    job = _job(engine, experiment_id)
    assert (job.state, job.attempt_count) == ("queued", 1)
    with Session(engine) as db:
        second = claim_next_attempt(db, host=host, supervisor_pid=os.getpid(), supervisor_start_ticks=process_start_ticks(os.getpid()))
        assert second is not None and second.attempt_number == 2


def test_cancellation_during_pure_computation_stops_the_child_and_cancels_the_job(contained, tmp_path):
    client, engine, actor, experiment_id, host = contained
    running = tmp_path / "computation-ready"
    supervisor = _supervisor("spin_cooperative", CONTAINMENT_EXTRACTION_READY_PATH=str(running))
    assert supervisor.stdout.readline().strip() == "ready"
    _wait(running.exists)
    attempt = _attempt(engine, experiment_id)
    assert attempt.backend_pid is None
    pid, ticks = attempt.child_pid, attempt.child_start_ticks
    with Session(engine) as db:
        job = db.get(ResponseJob, attempt.job_id)
        context = CommandContext(
            receipt_id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, actor=actor, audit=AuditContext.test("tester"),
            request=CommandRequest(operation="response_job.cancel", idempotency_key="cancel-1", path={}, body={},
                                   precondition=f'"response_job:{job.id}:{job.control_revision}"'),
        )
        cancel_job(db, context, job.id)
        db.commit()
    assert supervisor.stdout.readline().strip() == "done"
    supervisor.wait(timeout=10)
    assert not _alive(pid, ticks)
    attempt = _attempt(engine, experiment_id)
    assert attempt.terminal_reason == "cancelled" and attempt.released_at is not None
    assert _job(engine, experiment_id).state == "cancelled"


def test_wall_timer_ends_the_child_with_parent_and_watchdog_gone(contained, tmp_path):
    client, engine, actor, experiment_id, host = contained
    running = tmp_path / "computation-ready"
    supervisor = _supervisor(
        "spin_uncooperative", RESPONSE_WALL_DEADLINE_SECONDS="4",
        RESPONSE_SQL_DEADLINE_SECONDS="3", CONTAINMENT_EXTRACTION_READY_PATH=str(running),
    )
    assert supervisor.stdout.readline().strip() == "ready"
    _wait(running.exists)
    attempt = _attempt(engine, experiment_id)
    assert attempt.backend_pid is None
    pid, ticks = attempt.child_pid, attempt.child_start_ticks
    _kill(supervisor)
    assert _alive(pid, ticks)
    _wait(lambda: not _alive(pid, ticks), timeout=8)
    assert _attempt(engine, experiment_id).released_at is None


def test_recycled_pid_identity_is_never_signalled_but_counts_as_exit(contained):
    client, engine, actor, experiment_id, host = contained
    bystander = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        ticks = process_start_ticks(bystander.pid)
        with Session(engine) as db:
            claimed = claim_next_attempt(db, host=host, supervisor_pid=os.getpid(), supervisor_start_ticks=process_start_ticks(os.getpid()), lease_seconds=1)
            db.execute(text("UPDATE response_job_attempts SET child_pid = :pid, child_start_ticks = :ticks WHERE id = :id"),
                       {"pid": bystander.pid, "ticks": ticks - 1, "id": claimed.attempt_id})
            db.commit()
        assert ResponseWatchdog(engine, host=host, now=clock_after(1.5)).run_once() == 1
        assert bystander.poll() is None
        attempt = _attempt(engine, experiment_id)
        assert attempt.released_at is not None and attempt.terminal_reason == "lease_expired"
    finally:
        bystander.kill()
        bystander.wait()


def test_foreign_host_attempts_are_left_alone(contained):
    client, engine, actor, experiment_id, host = contained
    with Session(engine) as db:
        claimed = claim_next_attempt(db, host=HostIdentity(boot_id=uuid4(), pid_namespace_inode=1, service_instance_id=uuid4()),
                                     supervisor_pid=4242, supervisor_start_ticks=1, lease_seconds=1)
    assert ResponseWatchdog(engine, host=host, now=clock_after(1.5)).run_once() == 0
    assert _attempt(engine, experiment_id).released_at is None
    with Session(engine) as db:
        assert finalize_attempt(
            db,
            job_id=claimed.job_id,
            attempt_id=claimed.attempt_id,
            token=claimed.token,
            code="lease_expired",
            exit_confirmed=True,
            backend_confirmed=True,
            actor_name="containment-test",
        ) == "queued"
        db.commit()
    assert _attempt(engine, experiment_id).released_at is not None


def test_long_sql_backend_is_cancelled_then_terminated_by_identity(contained):
    client, engine, actor, experiment_id, host = contained
    supervisor = _supervisor("long_sql")
    assert supervisor.stdout.readline().strip() == "ready"
    attempt = _wait(lambda: (row := _attempt(engine, experiment_id)) and row.backend_pid and row)
    pid, ticks = attempt.child_pid, attempt.child_start_ticks
    _kill(supervisor)
    with Session(engine) as db:
        assert db.execute(text("SELECT count(*) FROM pg_stat_activity WHERE pid = :pid AND application_name = :name"),
                          {"pid": attempt.backend_pid, "name": attempt.backend_application_name}).scalar_one() == 1
    assert ResponseWatchdog(engine, host=host, now=clock_after(3.5)).run_once() == 1
    assert not _alive(pid, ticks)
    with Session(engine) as db:
        assert db.execute(text("SELECT count(*) FROM pg_stat_activity WHERE application_name = :name"),
                          {"name": attempt.backend_application_name}).scalar_one() == 0
    attempt = _attempt(engine, experiment_id)
    assert attempt.released_at is not None and attempt.backend_pid is None


def test_surviving_supervisor_proves_sql_backend_absence_before_cancel_release(contained):
    client, engine, actor, experiment_id, host = contained
    supervisor = _supervisor("long_sql", CONTAINMENT_PROVE_RELEASE="1")
    try:
        assert supervisor.stdout.readline().strip() == "ready"
        attempt = _wait(lambda: (row := _attempt(engine, experiment_id)) and row.backend_pid and row)
        def sleeping():
            with Session(engine) as db:
                return db.execute(text("SELECT count(*) FROM pg_stat_activity WHERE pid=:pid AND wait_event='PgSleep'"),
                                  {"pid": attempt.backend_pid}).scalar_one() == 1
        _wait(sleeping)
        assert attempt.released_at is None
        with Session(engine) as db:
            job = db.get(ResponseJob, attempt.job_id)
            context = CommandContext(
                receipt_id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, actor=actor, audit=AuditContext.test("tester"),
                request=CommandRequest(operation="response_job.cancel", idempotency_key="cancel-sql", path={}, body={},
                                       precondition=f'"response_job:{job.id}:{job.control_revision}"'),
            )
            cancel_job(db, context, job.id)
            db.commit()
        output, _ = supervisor.communicate(timeout=20)
        assert supervisor.returncode == 0
        assert output.splitlines() == ["backend absent before release", "done"]
        assert not _alive(attempt.child_pid, attempt.child_start_ticks)
        final = _attempt(engine, experiment_id)
        assert final.released_at is not None and final.exit_confirmed_at is not None
        assert final.backend_pid is None and final.terminal_reason == "cancelled"
        assert _job(engine, experiment_id).state == "cancelled"
    finally:
        if supervisor.poll() is None:
            _kill(supervisor)


def test_same_volume_device_admits_and_a_different_device_is_refused(contained, guarded_database):
    client, engine, actor, experiment_id, host = contained
    volume = Path("/app/storage/uploads")
    root = volume / f"containment-{uuid4()}"
    root.mkdir(parents=True)
    other = Path("/run/fermplot-containment") / f"containment-{uuid4()}"
    other.mkdir()
    try:
        assert root.stat().st_dev != other.stat().st_dev
        with Session(engine) as db:
            db.add(RetainedStorageCapacity(id=1, volume_device=root.stat().st_dev, minimum_free_bytes=0,
                                           measurement_digest="0" * 64))
            db.commit()
        admitted = reserve_retained_upload(engine, workspace_id=DEVELOPMENT_SANDBOX_ID, request_id=uuid4(), max_bytes=16, storage_root=root)
        assert isinstance(admitted, UUID)
        with pytest.raises(RetainedStorageError, match="retained_capacity_volume_mismatch"):
            reserve_retained_upload(engine, workspace_id=DEVELOPMENT_SANDBOX_ID, request_id=uuid4(), max_bytes=16, storage_root=other)
    finally:
        for path in (root, other):
            for child in sorted(path.rglob("*"), reverse=True):
                child.unlink() if child.is_file() else child.rmdir()
            path.rmdir()


def test_a_child_beyond_its_address_space_cap_fails_closed_and_frees_its_slot(contained):
    """The cap is applied before the work runs, so scripted work cannot escape it."""
    client, engine, actor, experiment_id, host = contained
    supervisor = _supervisor("allocate_beyond_cap", RESPONSE_ADDRESS_SPACE_BYTES="536870912")
    try:
        assert supervisor.stdout.readline().strip() == "ready"
        assert supervisor.stdout.readline().strip() == "done"
    finally:
        _kill(supervisor)
    attempt = _attempt(engine, experiment_id)
    # cap_not_applied is what the scripted child reports if it can allocate past the
    # limit, so this equality is what distinguishes an enforced cap from an absent one.
    assert attempt.terminal_reason == "internal_error"
    assert attempt.exit_confirmed_at is not None
    assert attempt.released_at is not None and attempt.backend_pid is None
    assert _job(engine, experiment_id).state == "failed"


@pytest.mark.parametrize("stage,mode", [
    (stage, mode) for stage in ["startup", "final"]
    for mode in ["partial", "steady", "oversize", "exit"]
] + [("final", "valid")])
def test_incomplete_worker_frames_preserve_control_and_release_proofs(
    contained, monkeypatch, tmp_path, stage, mode
):
    client, engine, actor, experiment_id, host = contained
    marker = tmp_path / "framing-ready"
    supervisor = _supervisor(
        "unused", RESPONSE_CHILD_MODULE="tests.framing_child", FRAMING_STAGE=stage,
        FRAMING_MODE=mode, FRAMING_MARKER=str(marker),
        RESPONSE_WALL_DEADLINE_SECONDS="3", RESPONSE_SQL_DEADLINE_SECONDS="1",
    )
    try:
        assert supervisor.stdout.readline().strip() == "ready"
        _wait(marker.exists, timeout=5)
        if mode == "steady":
            held = _attempt(engine, experiment_id)
            assert held.released_at is None and held.exit_confirmed_at is None
            initial = held.heartbeat_at
            _wait(lambda: _attempt(engine, experiment_id).heartbeat_at > initial, timeout=2)
            with Session(engine) as db:
                job = db.get(ResponseJob, _job(engine, experiment_id).id)
                context = CommandContext(
                    receipt_id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID,
                    actor=actor, audit=AuditContext.test("tester"),
                    request=CommandRequest(
                        operation="response_job.cancel", idempotency_key="cancel-frame",
                        path={}, body={},
                        precondition=f'"response_job:{job.id}:{job.control_revision}"',
                    ),
                )
                cancel_job(db, context, job.id)
                db.commit()
        output, _ = supervisor.communicate(timeout=10)
        assert supervisor.returncode == 0
        assert output.strip() == "done"
        attempt = _attempt(engine, experiment_id)
        expected = {
            "partial": "deadline_exceeded",
            "steady": "cancelled",
            "valid": "preparation_refused",
            "oversize": "child_start_failed" if stage == "startup" else "internal_error",
            "exit": "child_start_failed" if stage == "startup" else "internal_error",
        }[mode]
        assert attempt.terminal_reason == expected
        assert attempt.exit_confirmed_at is not None and attempt.released_at is not None
        assert attempt.backend_pid is None
        assert (attempt.child_pid is not None) == (stage == "final")
        if mode == "steady":
            assert attempt.cancel_requested_at is not None
            assert _job(engine, experiment_id).state == "cancelled"
        with Session(engine) as db:
            assert db.query(ExperimentResponseResult).count() == 0
    finally:
        if supervisor.poll() is None:
            _kill(supervisor)
