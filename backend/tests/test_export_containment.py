"""Real Linux containment of the export worker; run by `make ci-export-containment`.

Every case runs the production coordinator against a real render process tree inside the
export image: the bundled renderer with Chromium for the byte-identical PDF and HTML
proofs, and a scripted child for the deadline, lease, memory, size and parent-death cases.
"""

import hashlib
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from datetime import timedelta
from html.parser import HTMLParser
from pathlib import Path
from threading import Thread
from time import monotonic, sleep
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models.domain import ReportExportAttempt, ReportExportFile, ReportExportRequest, Run
from app.workers.export_control import expire_lost_attempts
from app.workers import export_guardian
from app.workers.export_guardian import session_members
from app.workers.export_supervisor import ExportSupervisor
from app.workers.export_runtime import build_digests
from app.workers.process_identity import ChildHandle, HostIdentity
from app.workers.response_control import control_engine
from tests.report_fixtures import build_manifest, fixture_payload, four_kind_items
from tests.report_export_fixtures import (
    exports as exports,
    register_worker,
)
from tests.artifact_fixtures import series_study as series_study, artifact_study as artifact_study
from tests.report_publication_fixtures import (
    _document,
    _place,
    _published,
    study as study,
)
from tests.containment_fixtures import _wait, linux_only as linux_only

pytestmark = [pytest.mark.integration, pytest.mark.export_containment]
RENDER_ROOT = Path(os.environ.get("EXPORT_RENDER_ROOT", "/opt/fermplot-export"))
TEMP_ROOT = Path("/tmp/fermplot-export")
REAL_RENDERER = ["node", "--max-old-space-size=768", str(RENDER_ROOT / "render.js")]
SCRIPTED = [sys.executable, str(Path(__file__).with_name("export_containment_child.py"))]
BUILD = json.loads((RENDER_ROOT / "build.json").read_text()) if RENDER_ROOT.exists() else {}
SUPERVISOR_SCRIPT = """
import os, sys
from pathlib import Path
from uuid import uuid4
from app.workers.export_supervisor import ExportSupervisor
from app.workers.process_identity import HostIdentity
from app.workers.response_control import control_engine
engine = control_engine(os.environ["DATABASE_URL"], "export-containment-parent")
supervisor = ExportSupervisor(
    engine, host=HostIdentity.local(uuid4()), service_instance_id=uuid4(),
    renderer_build="c" * 64, render_command=[sys.executable, os.environ["CHILD_SCRIPT"]],
    temp_root=Path("/tmp/fermplot-export"), heartbeat_seconds=0.5, lease_seconds=3,
)
print("ready", flush=True)
supervisor.run_once()
print("done", flush=True)
"""


def _supervisor(exports, render_command, **overrides) -> ExportSupervisor:
    engine = control_engine(exports.database_url, "export-containment")
    return ExportSupervisor(
        engine,
        host=HostIdentity.local(uuid4()),
        service_instance_id=uuid4(),
        renderer_build=hashlib.sha256(json.dumps(BUILD).encode()).hexdigest(),
        render_command=render_command,
        temp_root=TEMP_ROOT,
        build_digests=build_digests(BUILD),
        heartbeat_seconds=0.5,
        **overrides,
    )


def _request(exports, export_format="pdf", publication_id=None) -> UUID:
    register_worker(exports.engine)
    response = exports.request(publication_id, body={"format": export_format})
    assert response.status_code == 202, response.text
    return UUID(response.json()["result"]["id"])


def _rows(exports, export_id):
    with Session(exports.engine) as db:
        request = db.get_one(ReportExportRequest, export_id)
        attempts = db.scalars(
            select(ReportExportAttempt)
            .where(ReportExportAttempt.request_id == export_id)
            .order_by(ReportExportAttempt.attempt_number)
        ).all()
        files = db.scalars(
            select(ReportExportFile).where(ReportExportFile.request_id == export_id)
        ).all()
        db.expunge_all()
    return request, attempts, files


def _no_work_left() -> None:
    assert [entry for entry in TEMP_ROOT.iterdir() if entry.name.startswith("export-")] == []


class _NumericCells(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.section: str | None = None
        self.values: dict[str, list[float]] = {}

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "section" and "data-item-key" in attributes:
            self.section = attributes["data-item-key"]
        if tag == "td" and attributes.get("class") == "numeric" and self.section:
            self.values.setdefault(self.section, []).append(float(attributes["data-value"]))

    def handle_endtag(self, tag):
        if tag == "section":
            self.section = None


@pytest.mark.parametrize("export_format", ["html", "pdf"])
def test_http_publication_renders_and_retains_real_export_bytes(study, export_format):
    items = _document(study)
    _place(study, items)
    publication_id = _published(study, items).json()["result"]["id"]
    detail = study.client.get(f"/api/report-publications/{publication_id}")
    assert detail.status_code == 200
    manifest = detail.json()["manifest"]
    register_worker(study.engine)
    queued = study.client.post(
        f"/api/report-publications/{publication_id}/exports",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": detail.headers["ETag"]},
        json={"format": export_format},
    )
    assert queued.status_code == 202, queued.text
    export_id = UUID(queued.json()["result"]["id"])
    context = SimpleNamespace(
        engine=study.engine,
        database_url=study.engine.url.render_as_string(hide_password=False),
    )
    assert _supervisor(context, REAL_RENDERER).run_once() is True
    request, attempts, files = _rows(context, export_id)
    assert request.state == "succeeded", request.failure_code
    (attempt,) = attempts
    assert attempt.terminal_reason == "rendered"
    assert attempt.child_pid and attempt.exit_confirmed_at and attempt.released_at
    (stored,) = files
    content = bytes(stored.content)
    assert stored.sha256 == hashlib.sha256(content).hexdigest()
    assert stored.byte_length == len(content)
    assert stored.digests["renderer"] == BUILD["renderer_sha256"]
    if export_format == "html":
        assert stored.digests["browser"] == "none"
        html = content.decode()
        parser = _NumericCells()
        parser.feed(html)
        assert sorted(parser.values["chart"]) == sorted([0, 1, 1, 3, 2, 5, 0, 2, 1, 6, 2, 10])
        assert sorted(parser.values["table"]) == [3, 6]
        assert sorted(parser.values["kpi"]) == [3, 6]
        assert 'class="kpi-value" data-value="4.5"' in html
        assert "g/L-report" in html
        assert "<svg" in html
    else:
        assert stored.digests["browser"].startswith("Chromium ")
        assert content.startswith(b"%PDF-")
        assert len(content) > 10_000
        assert b"/Type /Page" in content
    first = study.client.get(f"/api/report-exports/{export_id}/content")
    assert first.status_code == 200
    assert first.content == content
    assert first.headers["ETag"] == f'"{stored.sha256}"'
    with Session(study.engine) as db:
        db.get_one(Run, study.run_ids[0]).status = "archived"
        db.commit()
    unchanged = study.client.get(f"/api/report-publications/{publication_id}")
    assert unchanged.status_code == 200
    assert unchanged.json()["manifest"] == manifest
    assert unchanged.headers["ETag"] == detail.headers["ETag"]
    second = study.client.get(f"/api/report-exports/{export_id}/content")
    assert second.status_code == 200
    assert second.content == first.content
    assert second.headers["ETag"] == first.headers["ETag"]
    _no_work_left()


def test_the_real_renderer_publishes_a_pdf_that_downloads_byte_identically(exports):
    items = four_kind_items(copies=6)
    for item in items:
        item["title"] = "Long scientific label " * 7
        item["caption"] = "Reviewed source and quality context. " * 10
    manifest = build_manifest(items)
    manifest = exports.publish(manifest)
    export_id = _request(exports, "pdf", manifest.publication_id)
    supervisor = _supervisor(exports, REAL_RENDERER)
    assert supervisor.run_once() is True
    request, attempts, files = _rows(exports, export_id)
    assert request.state == "succeeded" and request.failure_code is None
    (attempt,) = attempts
    assert attempt.child_pid and attempt.child_start_ticks is not None
    assert attempt.terminal_reason == "rendered"
    assert attempt.exit_confirmed_at is not None and attempt.released_at is not None
    (stored,) = files
    content = bytes(stored.content)
    assert content[:5] == b"%PDF-" and len(content) > 20_000
    assert content.count(b"/Type /Page\n") >= 6
    assert stored.sha256 == hashlib.sha256(content).hexdigest()
    assert stored.byte_length == len(content)
    assert stored.media_type == "application/pdf"
    assert stored.digests["echarts"] == BUILD["echarts"]
    assert stored.digests["browser"].startswith("Chromium ")
    assert stored.digests["renderer"] == BUILD["renderer_sha256"]
    assert stored.digests["image"] == supervisor.renderer_build
    assert stored.filename.endswith(".pdf")

    exports.act_as(exports.viewer)
    first = exports.client.get(f"/api/report-exports/{export_id}/content")
    second = exports.client.get(f"/api/report-exports/{export_id}/content")
    assert first.status_code == 200
    assert first.content == content == second.content
    assert first.headers["ETag"] == f'"{stored.sha256}"'
    _no_work_left()


def test_the_real_renderer_html_carries_the_numbers_and_escapes_hostile_text(exports):
    items = four_kind_items()
    hostile = '<script>alert(1)</script> see https://example.test/x.png =HYPERLINK("x")'
    items[3]["payload"]["blocks"] = [
        {"type": "paragraph", "content": [{"type": "text", "value": hostile}]},
        {"type": "paragraph", "content": [{"type": "text", "value": '=HYPERLINK("x")'}]},
    ]
    from app.core.digests import payload_digest

    items[3]["payload_hash"] = payload_digest(items[3]["payload"])
    manifest = build_manifest(items, title="Hostile <b>title</b>")
    manifest = exports.publish(manifest)
    export_id = _request(exports, "html", manifest.publication_id)
    assert _supervisor(exports, REAL_RENDERER).run_once() is True
    request, _, files = _rows(exports, export_id)
    assert request.state == "succeeded"
    html = bytes(files[0].content).decode()
    assert files[0].media_type == "text/html; charset=utf-8"
    assert "<script>" not in html and "<b>title</b>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "&#39;=HYPERLINK(&quot;x&quot;)" in html
    assert " src=" not in html and " href=" not in html

    parser = _NumericCells()
    parser.feed(html)
    series = fixture_payload("timeseries-v1")["series"]
    expected = [
        value
        for entry in series
        for pair in zip(entry["times"], entry["values"])
        for value in pair
    ]
    assert parser.values["timeseries-v1-1"] == expected
    kpi = fixture_payload("kpi-v1")
    assert parser.values["kpi-v1-1"] == [entry["value"] for entry in kpi["contributors"]]


def test_the_probe_proves_the_browser_sandbox_and_the_empty_network(exports):
    probe = _supervisor(exports, REAL_RENDERER).probe()
    assert probe["ok"] is True, probe
    assert probe["sandbox"]["adequate"] is True
    assert probe["sandbox"]["seccompRenderers"] >= 1
    assert probe["network"] == "unreachable"
    assert probe["browser"].startswith("Chromium ")


def test_a_render_child_cannot_reach_the_database(exports, monkeypatch):
    monkeypatch.setenv("EXPORT_CHILD_MODE", "network")
    monkeypatch.setenv("EXPORT_CHILD_DATABASE_URL", exports.database_url)
    export_id = _request(exports)
    assert _supervisor(exports, SCRIPTED).run_once() is True
    _, _, files = _rows(exports, export_id)
    assert bytes(files[0].content).startswith(b"network unreachable: OSError")


def _hanging_child_pid(exports, export_id, timeout=20):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        _, attempts, _ = _rows(exports, export_id)
        if attempts and attempts[0].child_pid:
            return attempts[0].child_pid
        sleep(0.05)
    raise AssertionError("the render child never reported its identity")


@contextmanager
def _running_tree(exports, export_id):
    child_pid = _hanging_child_pid(exports, export_id)
    _, (attempt,), _ = _rows(exports, export_id)
    (workdir,) = TEMP_ROOT.glob(f"export-{attempt.id}-*")
    marker = workdir / "descendant.pid"
    _wait(marker.exists, timeout=5)
    with ExitStack() as cleanup:
        child = ChildHandle.open(child_pid, attempt.child_start_ticks)
        assert child is not None
        cleanup.callback(child.close)
        descendant = ChildHandle.open(int(marker.read_text()))
        assert descendant is not None
        cleanup.callback(descendant.close)
        assert not child.wait_exit(0) and not descendant.wait_exit(0)
        yield attempt, workdir, child, descendant


def test_the_deadline_ends_the_render_tree_and_publishes_nothing(exports, monkeypatch):
    monkeypatch.setenv("EXPORT_CHILD_MODE", "hang")
    export_id = _request(exports)
    supervisor = _supervisor(exports, SCRIPTED, wall_deadline_seconds=2)
    with ThreadPoolExecutor(max_workers=1) as executor:
        running = executor.submit(supervisor.run_once)
        with _running_tree(exports, export_id) as (attempt, workdir, child, descendant):
            assert running.result(timeout=30) is True
            assert child.wait_exit(0) and descendant.wait_exit(0)
            assert session_members(child.pid) == [] and not workdir.exists()
    request, (attempt,), files = _rows(exports, export_id)
    assert files == []
    assert request.state == "failed" and request.failure_code == "deadline_exceeded"
    assert request.attempt_count == 1 and attempt.terminal_reason == "deadline_exceeded"
    assert attempt.exit_confirmed_at is not None and attempt.released_at is not None
    _no_work_left()


def test_a_deadline_before_child_registration_fails_without_go(exports, monkeypatch):
    monkeypatch.setenv("EXPORT_CHILD_MODE", "render")
    export_id = _request(exports)
    original_gate = ExportSupervisor._gate_and_monitor
    child_pids, writes = [], []

    def expired_gate(supervisor, process, handle, claim, deadline):
        child_pids.append(handle.pid)
        original_write = process.stdin.write

        def write(value):
            writes.append(value)
            return original_write(value)

        monkeypatch.setattr(process.stdin, "write", write)
        with Session(exports.engine) as db:
            remaining = db.scalar(select(claim.wall_deadline_at - func.clock_timestamp()))
            sleep(max(remaining.total_seconds(), 0) + 0.05)
            assert db.scalar(select(func.clock_timestamp() >= claim.wall_deadline_at))
        return original_gate(supervisor, process, handle, claim, deadline)

    monkeypatch.setattr(ExportSupervisor, "_gate_and_monitor", expired_gate)
    assert _supervisor(exports, SCRIPTED, wall_deadline_seconds=2).run_once() is True
    request, attempts, files = _rows(exports, export_id)
    assert writes == [] and files == []
    assert request.state == "failed" and request.failure_code == "deadline_exceeded"
    assert request.attempt_count == 1
    (attempt,) = attempts
    assert attempt.terminal_reason == "deadline_exceeded" and attempt.child_pid is None
    assert attempt.exit_confirmed_at is not None and attempt.released_at is not None
    (child_pid,) = child_pids
    assert session_members(child_pid) == []
    _no_work_left()


@pytest.mark.parametrize("stage", ["directory", "registration"])
def test_guardian_reply_refusal_cleans_the_attempt_before_go(exports, monkeypatch, stage):
    export_id = _request(exports)
    registered_pids = []
    original_register = export_guardian.GuardedDirectory.register

    def register(guard, handle):
        registered_pids.append(handle.pid)
        original_register(guard, handle)

    monkeypatch.setattr(export_guardian.GuardedDirectory, "register", register)
    if stage == "directory":
        monkeypatch.setattr(export_guardian, "DIRECTORY_REPLY_BYTES", 1)
    else:
        monkeypatch.setattr(export_guardian, "REGISTRATION_REPLY", b"r")
    with pytest.raises(RuntimeError, match="frame_too_large"):
        _supervisor(exports, SCRIPTED).run_once()
    assert len(registered_pids) == (stage == "registration")
    for pid in registered_pids:
        assert session_members(pid) == []
    _, _, files = _rows(exports, export_id)
    assert files == []
    _no_work_left()


def test_a_lost_lease_kills_the_render_and_requeues(exports, monkeypatch):
    monkeypatch.setenv("EXPORT_CHILD_MODE", "slow")
    monkeypatch.setenv("EXPORT_CHILD_SLEEP_SECONDS", "8")
    export_id = _request(exports)
    supervisor = _supervisor(exports, SCRIPTED)
    run = Thread(target=supervisor.run_once)
    run.start()
    child_pid = _hanging_child_pid(exports, export_id)
    with Session(exports.engine) as db:
        db.execute(
            text(
                "UPDATE report_export_attempts"
                " SET lease_expires_at = claimed_at + interval '1 millisecond'"
                " WHERE request_id = :request"
            ),
            {"request": export_id},
        )
        db.commit()
        assert expire_lost_attempts(db) == 1
    run.join(30)
    assert not run.is_alive()
    request, attempts, files = _rows(exports, export_id)
    assert files == []
    assert request.state == "queued" and request.attempt_count == 1
    assert attempts[0].terminal_reason == "lease_expired"
    assert attempts[0].exit_confirmed_at is not None
    assert session_members(child_pid) == []

    monkeypatch.setenv("EXPORT_CHILD_MODE", "render")
    assert supervisor.run_once() is True
    request, attempts, files = _rows(exports, export_id)
    assert request.state == "succeeded" and request.attempt_count == 2
    assert [attempt.attempt_number for attempt in attempts] == [1, 2]
    assert files[0].attempt_id == attempts[1].id


def test_memory_beyond_the_cap_fails_closed_without_retry(exports, monkeypatch):
    monkeypatch.setenv("EXPORT_CHILD_MODE", "allocate")
    export_id = _request(exports)
    assert _supervisor(exports, SCRIPTED, data_limit_bytes=256 * 1024**2).run_once() is True
    request, attempts, files = _rows(exports, export_id)
    assert files == []
    assert request.state == "failed" and request.failure_code == "render_crashed"
    assert request.attempt_count == 1 and attempts[0].released_at is not None
    _no_work_left()


def test_an_oversized_output_is_refused_without_retry(exports, monkeypatch):
    monkeypatch.setenv("EXPORT_CHILD_MODE", "oversize")
    export_id = _request(exports)
    assert _supervisor(exports, SCRIPTED).run_once() is True
    request, _, files = _rows(exports, export_id)
    assert files == []
    assert request.state == "failed" and request.failure_code == "output_too_large"
    _no_work_left()


def test_a_dead_coordinator_removes_the_whole_render_tree_and_directory(exports, monkeypatch):
    monkeypatch.setenv("EXPORT_CHILD_MODE", "hang")
    export_id = _request(exports)
    parent = subprocess.Popen(
        [sys.executable, "-c", SUPERVISOR_SCRIPT],
        stdout=subprocess.PIPE,
        text=True,
        bufsize=1,
        env={
            **os.environ,
            "DATABASE_URL": exports.database_url,
            "CHILD_SCRIPT": SCRIPTED[1],
            "PYTHONPATH": str(Path(__file__).resolve().parents[1]),
        },
    )
    try:
        assert parent.stdout.readline().strip() == "ready"
        with _running_tree(exports, export_id) as (attempt, workdir, child, descendant):
            parent.kill()
            parent.wait(10)
            assert child.wait_exit(5), "the render child outlived its coordinator"
            assert descendant.wait_exit(5), "the descendant outlived its coordinator"
            _wait(lambda: not session_members(child.pid) and not workdir.exists(), timeout=10)
        _no_work_left()
    finally:
        if parent.poll() is None:
            parent.kill()
    request, attempts, files = _rows(exports, export_id)
    assert files == []
    assert request.state == "running" and attempts[0].finished_at is None
    with Session(exports.engine) as db:
        db.execute(
            text(
                "UPDATE report_export_attempts"
                " SET lease_expires_at = claimed_at + interval '1 millisecond'"
                " WHERE request_id = :request"
            ),
            {"request": export_id},
        )
        db.commit()
        assert expire_lost_attempts(db) == 1
    request, attempts, files = _rows(exports, export_id)
    assert request.state == "queued" and files == []
    assert attempts[0].terminal_reason == "lease_expired" and attempts[0].released_at is None
    assert request.finished_at is None
    assert timedelta(0) <= attempts[0].finished_at - attempts[0].claimed_at
