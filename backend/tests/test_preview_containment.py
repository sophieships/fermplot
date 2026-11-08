"""Real Linux containment of response previews; run by `make ci-response-containment`.

Every case spawns a real preview supervisor process driving the scripted child through
the production handshake, pidfd, cancellation and backend-absence paths. A skipped native
run is not containment evidence.
"""

import os
import subprocess
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.attempt_policies import FAMILY_POLICIES
from app.models.domain import ScientificPreviewAttempt
from app.schemas.response_preview import ResponsePreviewRequest
from app.services.response_preview import admit_preview, cancel_preview
from app.workers.preview_supervisor import PREVIEW_WORK_ADDRESS_SPACE_BYTES
from app.workers.process_identity import ChildHandle, HostIdentity
from app.workers.response_control import control_engine
from app.workers.response_watchdog import ResponseWatchdog
from tests.response_fixtures import _spec, responses as responses
from tests.preview_fixtures import (
    previewable as previewable,
)
from tests.containment_fixtures import _alive, _wait, linux_only as linux_only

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
    work_address_space_bytes=int(os.environ["PREVIEW_WORK_ADDRESS_SPACE_BYTES"]),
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


@pytest.fixture
def contained_preview(previewable, monkeypatch, tmp_path):
    monkeypatch.setenv("RESPONSE_SERVICE_INSTANCE_ID", str(uuid4()))
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    monkeypatch.setenv("PREVIEW_RUNNING_MARKER", str(tmp_path / "preview-running"))
    return previewable


@contextmanager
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
            "PREVIEW_WORK_ADDRESS_SPACE_BYTES": str(PREVIEW_WORK_ADDRESS_SPACE_BYTES),
            **env,
        },
    )
    try:
        assert process.stdout.readline().strip() == "ready"
        yield process
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=10)


def _preview(engine) -> ScientificPreviewAttempt | None:
    with Session(engine) as db:
        return db.execute(
            select(ScientificPreviewAttempt)
            .order_by(ScientificPreviewAttempt.created_at.desc())
            .limit(1)
        ).scalar_one_or_none()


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
    with _supervisor("slow_count") as supervisor:
        preview = _queue_preview(contained_preview)
        registered = _wait(lambda: _preview(contained_preview.engine).backend_pid)
        with Session(contained_preview.engine) as db:
            cancel_preview(db, preview.id, preview.token)
            db.commit()
        assert supervisor.stdout.readline().strip() == "done"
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
    with _supervisor("short_statements") as supervisor:
        preview = _queue_preview(contained_preview)
        assert supervisor.stdout.readline().strip() == "done"
    with Session(contained_preview.engine) as db:
        final = db.get(ScientificPreviewAttempt, preview.id)
        assert final.terminal_reason == "preview_deadline_exceeded"
        assert final.exit_confirmed_at is not None and final.released_at is not None
        assert final.payload is None


def test_the_wall_timer_ends_running_work_after_parent_loss(contained_preview):
    with _supervisor("spin_uncooperative") as supervisor:
        preview = _queue_preview(contained_preview)
        _wait(Path(os.environ["PREVIEW_RUNNING_MARKER"]).exists)
        held = _preview(contained_preview.engine)
        assert held.backend_pid is None and held.released_at is None
        supervisor.kill()
        supervisor.wait(timeout=10)
        assert _alive(held.child_pid, held.child_start_ticks)
        _wait(
            lambda: not _alive(held.child_pid, held.child_start_ticks),
            timeout=FAMILY_POLICIES["preview"].wall_deadline_seconds,
        )
        assert _preview(contained_preview.engine).released_at is None
        assert datetime.now(timezone.utc) >= preview.deadline_at


def test_a_child_that_never_frames_its_report_is_refused_without_a_payload(contained_preview):
    with _supervisor("unframed_report") as supervisor:
        preview = _queue_preview(contained_preview)
        assert supervisor.stdout.readline().strip() == "done"
    with Session(contained_preview.engine) as db:
        final = db.get(ScientificPreviewAttempt, preview.id)
        assert final.terminal_reason == "preview_payload_too_large"
        assert final.payload is None and final.released_at is not None


@pytest.mark.parametrize("mode", ["spin_cooperative", "spin_uncooperative"])
def test_cancellation_ends_running_work_before_its_deadline(contained_preview, mode):
    with _supervisor(mode) as supervisor:
        preview = _queue_preview(contained_preview)
        _wait(Path(os.environ["PREVIEW_RUNNING_MARKER"]).exists)
        child = _preview(contained_preview.engine)
        with Session(contained_preview.engine) as db:
            cancel_preview(db, preview.id, preview.token)
            db.commit()
        output, _ = supervisor.communicate(timeout=FAMILY_POLICIES["preview"].wall_deadline_seconds)
        assert supervisor.returncode == 0 and output.strip() == "done"
        assert datetime.now(timezone.utc) < preview.deadline_at
        assert not _alive(child.child_pid, child.child_start_ticks)
    with Session(contained_preview.engine) as db:
        final = db.get(ScientificPreviewAttempt, preview.id)
        assert final.terminal_reason == "preview_cancelled"
        assert final.exit_confirmed_at is not None and final.backend_pid is None
        assert final.payload is None and final.released_at is not None


def _watchdog() -> ResponseWatchdog:
    engine = control_engine(os.environ["DATABASE_URL"], "containment-preview-watchdog")
    return ResponseWatchdog(engine, host=HostIdentity.local(uuid4()))


def test_the_watchdog_releases_a_running_orphan_only_after_proven_exit(
    contained_preview, monkeypatch
):
    with _supervisor("spin_uncooperative") as supervisor:
        preview = _queue_preview(contained_preview)
        _wait(Path(os.environ["PREVIEW_RUNNING_MARKER"]).exists)
        child = _preview(contained_preview.engine)
        supervisor.kill()
        supervisor.wait(timeout=10)
        with Session(contained_preview.engine) as db:
            cancel_preview(db, preview.id, preview.token)
            db.commit()
        assert _alive(child.child_pid, child.child_start_ticks)
        with monkeypatch.context() as patch:
            patch.setattr(ChildHandle, "terminate", lambda *_a, **_k: False)
            assert _watchdog().run_once() == 0
        retained = _preview(contained_preview.engine)
        assert retained.released_at is None and retained.exit_confirmed_at is None
        assert retained.child_pid == child.child_pid
        assert _alive(child.child_pid, child.child_start_ticks)
        assert _watchdog().run_once() == 1
        assert datetime.now(timezone.utc) < preview.deadline_at
        assert not _alive(child.child_pid, child.child_start_ticks)
    released = _preview(contained_preview.engine)
    assert released.released_at is not None and released.exit_confirmed_at is not None
    assert released.terminal_reason == "preview_cancelled"
    assert released.backend_pid is None and released.payload is None


def test_a_real_child_success_reaches_the_caller_as_a_two_hundred(contained_preview):
    with _supervisor("unused", child_module="app.workers.preview_child"):
        response = contained_preview.client.post(
            f"/api/experiments/{contained_preview.experiment_id}/responses/preview",
            json={
                "run_id": str(contained_preview.run_id),
                "spec": _spec(contained_preview.catalogue),
            },
        )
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
