"""Real Linux containment of response previews; run by `make ci-response-containment`.

Every case spawns a real preview supervisor process driving the scripted child through
the production handshake, pidfd, cancellation and backend-absence paths. A skipped native
run is not containment evidence.
"""

import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models.domain import ScientificPreviewAttempt
from app.schemas.response_preview import PREVIEW_TOTAL_SECONDS
from app.schemas.response_preview import ResponsePreviewRequest
from app.services.response_preview import admit_preview, cancel_preview
from app.workers.preview_supervisor import PREVIEW_ADDRESS_SPACE_BYTES
from app.workers.process_identity import ChildHandle, HostIdentity, require_linux_pidfd
from app.workers.response_control import control_engine
from app.workers.response_watchdog import ResponseWatchdog
from tests.response_fixtures import _spec, responses
from tests.preview_fixtures import (  # noqa: F401
    _claim_with_backend,
    _dead_pid,
    previewable,
)

pytestmark = [pytest.mark.integration, pytest.mark.containment]
SUPERVISOR_SCRIPT = """
import os, time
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
    address_space_bytes=int(os.environ["PREVIEW_ADDRESS_SPACE_BYTES"]),
    child_module=os.environ["PREVIEW_CHILD_MODULE"],
)
print("ready", flush=True)
deadline = time.monotonic() + 120
while time.monotonic() < deadline:
    if supervisor.run_once():
        break
    time.sleep(0.02)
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


def _supervisor(mode: str, *, child_module="tests.preview_containment_child", **env):
    """Start a real preview consumer and wait until it is polling for work."""
    process = subprocess.Popen(
        [sys.executable, "-c", SUPERVISOR_SCRIPT],
        stdout=subprocess.PIPE,
        text=True,
        bufsize=1,
        env={
            **os.environ,
            "PREVIEW_CHILD_MODE": mode,
            "PREVIEW_CHILD_MODULE": child_module,
            "PREVIEW_ADDRESS_SPACE_BYTES": str(PREVIEW_ADDRESS_SPACE_BYTES),
            **env,
        },
    )
    assert process.stdout.readline().strip() == "ready"
    return process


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
    """Admit one preview through the real service, keeping its original ten-second deadline.

    The route is not used here because it cancels its own request when the wait runs out,
    and no deadline is rewritten: the child must live inside the budget it really has.
    """
    with Session(fixture.engine) as db:
        preview = admit_preview(
            db,
            fixture.actor,
            fixture.experiment_id,
            ResponsePreviewRequest(run_id=fixture.run_id, spec=_spec(fixture.catalogue)),
        )
        db.expunge(preview)
        db.commit()
    return preview


def test_a_slow_count_is_cancelled_then_terminated_by_exact_backend_identity(contained_preview):
    supervisor = _supervisor("slow_count")
    try:
        preview = _queue_preview(contained_preview)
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
    supervisor = _supervisor("short_statements")
    try:
        preview = _queue_preview(contained_preview)
        assert supervisor.stdout.readline().strip() == "done"
    finally:
        supervisor.kill()
        supervisor.wait(timeout=10)
    with Session(contained_preview.engine) as db:
        final = db.get(ScientificPreviewAttempt, preview.id)
        assert final.terminal_reason == "preview_deadline_exceeded"
        assert final.exit_confirmed_at is not None and final.released_at is not None
        assert final.payload is None


def test_an_uncooperative_child_is_killed_through_its_pidfd_and_its_slot_released(
    contained_preview,
):
    supervisor = _supervisor("spin_uncooperative")
    try:
        preview = _queue_preview(contained_preview)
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
    supervisor = _supervisor("spin_cooperative")
    try:
        preview = _queue_preview(contained_preview)
        child = _wait(lambda: _preview(contained_preview.engine).child_pid)
        ticks = _preview(contained_preview.engine).child_start_ticks
    finally:
        supervisor.kill()
        supervisor.wait(timeout=10)
    with Session(contained_preview.engine) as db:
        held = db.get(ScientificPreviewAttempt, preview.id)
        assert held.released_at is None and held.child_pid == child
    # The child's own wall timer ends it without either control process.
    _wait(lambda: not _alive(child, ticks), timeout=PREVIEW_TOTAL_SECONDS + 10)


def test_a_child_that_never_frames_its_report_is_refused_without_a_payload(contained_preview):
    supervisor = _supervisor("unframed_report")
    try:
        preview = _queue_preview(contained_preview)
        assert supervisor.stdout.readline().strip() == "done"
    finally:
        supervisor.kill()
        supervisor.wait(timeout=10)
    with Session(contained_preview.engine) as db:
        final = db.get(ScientificPreviewAttempt, preview.id)
        assert final.terminal_reason == "preview_payload_too_large"
        assert final.payload is None and final.released_at is not None


def test_a_caller_disconnect_cancels_the_preview_and_publishes_no_output(contained_preview):
    supervisor = _supervisor("spin_cooperative")
    try:
        preview = _queue_preview(contained_preview)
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


def _await_deadline(fixture, preview) -> None:
    _wait(
        lambda: _preview(fixture.engine).deadline_at
        <= datetime.now(timezone.utc),
        timeout=PREVIEW_TOTAL_SECONDS + 5,
    )


def _watchdog() -> ResponseWatchdog:
    engine = control_engine(os.environ["DATABASE_URL"], "containment-preview-watchdog")
    return ResponseWatchdog(engine, host=HostIdentity.local(uuid4()))


def test_the_watchdog_terminates_an_orphaned_child_through_its_pidfd(contained_preview):
    """The supervisor dies mid-run; only the watchdog can end the child and free the slot."""
    supervisor = _supervisor("spin_cooperative")
    preview = _queue_preview(contained_preview)
    try:
        child = _wait(lambda: _preview(contained_preview.engine).child_pid)
        ticks = _preview(contained_preview.engine).child_start_ticks
    finally:
        supervisor.kill()
        supervisor.wait(timeout=10)
    assert _alive(child, ticks)
    _await_deadline(contained_preview, preview)
    assert _watchdog().run_once() >= 1
    assert not _alive(child, ticks)
    with Session(contained_preview.engine) as db:
        recovered = db.get(ScientificPreviewAttempt, preview.id)
        assert recovered.terminal_reason == "preview_deadline_exceeded"
        assert recovered.exit_confirmed_at is not None
        assert recovered.released_at is not None and recovered.backend_pid is None
        assert recovered.payload is None


def test_a_child_the_watchdog_cannot_prove_dead_keeps_its_slot(contained_preview, monkeypatch):
    """Unproven termination must retain occupancy, not release it on a signal alone.

    The preview is cancelled rather than left to expire: waiting for the deadline would
    race the child's own wall timer, and this case needs the child still running.
    """
    supervisor = _supervisor("spin_cooperative")
    preview = _queue_preview(contained_preview)
    try:
        child = _wait(lambda: _preview(contained_preview.engine).child_pid)
        ticks = _preview(contained_preview.engine).child_start_ticks
    finally:
        supervisor.kill()
        supervisor.wait(timeout=10)
    with Session(contained_preview.engine) as db:
        cancel_preview(db, preview.id, preview.token)
        db.commit()
    assert _alive(child, ticks)
    monkeypatch.setattr(ChildHandle, "terminate", lambda *_a, **_k: False)
    assert _watchdog().run_once() == 0
    with Session(contained_preview.engine) as db:
        retained = db.get(ScientificPreviewAttempt, preview.id)
        assert retained.released_at is None and retained.exit_confirmed_at is None
        assert retained.child_pid == child
    monkeypatch.undo()
    assert _watchdog().run_once() >= 1
    assert not _alive(child, ticks)
    with Session(contained_preview.engine) as db:
        released = db.get(ScientificPreviewAttempt, preview.id)
        assert released.released_at is not None and released.terminal_reason == "preview_cancelled"


def test_a_real_child_success_reaches_the_caller_as_a_two_hundred(contained_preview):
    """The production child, the production consumer and the route, end to end.

    The science was never the broken part: what failed was handing the finished payload
    back over a row the consumer had already released. The child module only registers
    the responses capability the release build will register; it scripts no work.
    """
    supervisor = _supervisor("unused", child_module="app.workers.preview_child")
    try:
        response = contained_preview.client.post(
            f"/api/experiments/{contained_preview.experiment_id}/responses/preview",
            json={
                "run_id": str(contained_preview.run_id),
                "spec": _spec(contained_preview.catalogue),
            },
        )
    finally:
        supervisor.kill()
        supervisor.wait(timeout=10)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["committed"] is False and body["kind"] == "response_preview"
    assert body["snapshot"]["run_id"] == str(contained_preview.run_id)
    assert response.headers["Cache-Control"] == "private, no-store"
    with Session(contained_preview.engine) as db:
        delivered = db.scalars(select(ScientificPreviewAttempt)).one()
        assert delivered.terminal_reason == "prepared"
        assert delivered.exit_confirmed_at is not None
        assert delivered.released_at is not None and delivered.backend_pid is None
        assert delivered.payload is None and delivered.payload_bytes is None
