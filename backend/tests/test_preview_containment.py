"""Real Linux containment of response previews; run by `make ci-response-containment`.

Every case spawns a real preview supervisor process driving the scripted child through
the production handshake, pidfd, cancellation and backend-absence paths. A skipped native
run is not containment evidence.
"""

import os
import subprocess
import sys
import time
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models.domain import ScientificPreviewAttempt
from app.schemas.response_preview import PREVIEW_TOTAL_SECONDS
from app.services.response_preview import cancel_preview
from app.workers.process_identity import ChildHandle, require_linux_pidfd
from tests.test_response_preview import _post, previewable  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.containment]
SUPERVISOR_SCRIPT = """
import os
from pathlib import Path
from uuid import UUID
from app.workers.process_identity import HostIdentity
from app.workers.preview_supervisor import PreviewSupervisor
from app.workers.response_control import control_engine
engine = control_engine(os.environ["DATABASE_URL"], "containment-preview-supervisor")
supervisor = PreviewSupervisor(
    engine,
    host=HostIdentity.local(UUID(os.environ["RESPONSE_SERVICE_INSTANCE_ID"])),
    storage_root=Path(os.environ["UPLOAD_STORAGE_DIR"]),
    child_module="tests.preview_containment_child",
)
print("ready", flush=True)
supervisor.run_once()
print("done", flush=True)
"""


@pytest.fixture(autouse=True)
def linux_only():
    require_linux_pidfd()


@pytest.fixture
def contained_preview(previewable, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setenv("RESPONSE_SERVICE_INSTANCE_ID", str(uuid4()))
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    return previewable


def _supervisor(mode: str, **env) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-c", SUPERVISOR_SCRIPT],
        stdout=subprocess.PIPE,
        text=True,
        bufsize=1,
        env={**os.environ, "PREVIEW_CHILD_MODE": mode, **env},
    )


def _wait(predicate, *, timeout: float = 30.0, interval: float = 0.1):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    raise AssertionError("condition not reached in time")


def _preview(engine) -> ScientificPreviewAttempt | None:
    with Session(engine) as db:
        return db.execute(
            select(ScientificPreviewAttempt)
            .order_by(ScientificPreviewAttempt.created_at.desc())
            .limit(1)
        ).scalar_one_or_none()


def _alive(pid: int, start_ticks: int) -> bool:
    handle = ChildHandle.open(pid, start_ticks)
    if handle is None:
        return False
    try:
        return not handle.wait_exit(0)
    finally:
        handle.close()


def _queue_preview(fixture) -> ScientificPreviewAttempt:
    """Admit one preview through the real route and leave it unclaimed for the supervisor."""
    _post(fixture)
    preview = _wait(lambda: _preview(fixture.engine))
    with Session(fixture.engine) as db:
        db.execute(
            text(
                "UPDATE scientific_preview_attempts SET cancel_requested_at = NULL,"
                " deadline_at = now() + interval '120 seconds'"
            )
        )
        db.commit()
    return preview


def test_a_slow_count_is_cancelled_then_terminated_by_exact_backend_identity(contained_preview):
    preview = _queue_preview(contained_preview)
    supervisor = _supervisor("slow_count")
    try:
        assert supervisor.stdout.readline().strip() == "ready"
        registered = _wait(lambda: _preview(contained_preview.engine).backend_pid)
        with Session(contained_preview.engine) as db:
            cancel_preview(db, preview.id, preview.token)
            db.commit()
        assert supervisor.stdout.readline().strip() == "done"
    finally:
        supervisor.kill()
        supervisor.wait(timeout=10)
    with Session(contained_preview.engine) as db:
        final = db.get(ScientificPreviewAttempt, preview.id)
        assert final.terminal_reason == "preview_cancelled"
        assert final.released_at is not None and final.backend_pid is None
        assert (
            db.execute(
                text(
                    "SELECT count(*) FROM pg_stat_activity WHERE pid = :pid"
                    " AND application_name LIKE 'fermplot-response-preview:%'"
                ),
                {"pid": registered},
            ).scalar_one()
            == 0
        )


def test_a_child_looping_over_short_statements_is_ended_at_the_original_deadline(
    contained_preview,
):
    preview = _queue_preview(contained_preview)
    with Session(contained_preview.engine) as db:
        db.execute(
            text("UPDATE scientific_preview_attempts SET deadline_at = now() + interval '4 seconds'")
        )
        db.commit()
    supervisor = _supervisor("short_statements")
    try:
        assert supervisor.stdout.readline().strip() == "ready"
        assert supervisor.stdout.readline().strip() == "done"
    finally:
        supervisor.kill()
        supervisor.wait(timeout=10)
    with Session(contained_preview.engine) as db:
        final = db.get(ScientificPreviewAttempt, preview.id)
        assert final.terminal_reason in {"preview_deadline_exceeded", "preview_cancelled"}
        assert final.exit_confirmed_at is not None and final.released_at is not None
        assert final.payload is None


def test_an_uncooperative_child_is_killed_through_its_pidfd_and_its_slot_released(
    contained_preview,
):
    preview = _queue_preview(contained_preview)
    with Session(contained_preview.engine) as db:
        db.execute(
            text("UPDATE scientific_preview_attempts SET deadline_at = now() + interval '3 seconds'")
        )
        db.commit()
    supervisor = _supervisor("spin_uncooperative")
    try:
        assert supervisor.stdout.readline().strip() == "ready"
        child = _wait(lambda: _preview(contained_preview.engine).child_pid)
        ticks = _preview(contained_preview.engine).child_start_ticks
        assert supervisor.stdout.readline().strip() == "done"
    finally:
        supervisor.kill()
        supervisor.wait(timeout=10)
    assert not _alive(child, ticks)
    with Session(contained_preview.engine) as db:
        final = db.get(ScientificPreviewAttempt, preview.id)
        assert final.released_at is not None and final.payload is None


def test_losing_the_supervisor_leaves_no_orphan_and_holds_the_slot(contained_preview):
    preview = _queue_preview(contained_preview)
    supervisor = _supervisor("spin_cooperative")
    try:
        assert supervisor.stdout.readline().strip() == "ready"
        child = _wait(lambda: _preview(contained_preview.engine).child_pid)
        ticks = _preview(contained_preview.engine).child_start_ticks
    finally:
        supervisor.kill()
        supervisor.wait(timeout=10)
    with Session(contained_preview.engine) as db:
        held = db.get(ScientificPreviewAttempt, preview.id)
        assert held.released_at is None and held.child_pid == child
    # The child's own wall timer ends it without either control process.
    _wait(lambda: not _alive(child, ticks), timeout=PREVIEW_TOTAL_SECONDS + 130)


def test_a_child_that_never_frames_its_report_is_refused_without_a_payload(contained_preview):
    preview = _queue_preview(contained_preview)
    supervisor = _supervisor("unframed_report")
    try:
        assert supervisor.stdout.readline().strip() == "ready"
        assert supervisor.stdout.readline().strip() == "done"
    finally:
        supervisor.kill()
        supervisor.wait(timeout=10)
    with Session(contained_preview.engine) as db:
        final = db.get(ScientificPreviewAttempt, preview.id)
        assert final.terminal_reason == "preview_payload_too_large"
        assert final.payload is None and final.released_at is not None


def test_a_caller_disconnect_cancels_the_preview_and_publishes_no_output(contained_preview):
    preview = _queue_preview(contained_preview)
    supervisor = _supervisor("spin_cooperative")
    try:
        assert supervisor.stdout.readline().strip() == "ready"
        _wait(lambda: _preview(contained_preview.engine).child_pid)
        with Session(contained_preview.engine) as db:
            cancel_preview(db, preview.id, preview.token)
            db.commit()
        assert supervisor.stdout.readline().strip() == "done"
    finally:
        supervisor.kill()
        supervisor.wait(timeout=10)
    with Session(contained_preview.engine) as db:
        final = db.get(ScientificPreviewAttempt, preview.id)
        assert final.terminal_reason == "preview_cancelled"
        assert final.payload is None and final.released_at is not None
