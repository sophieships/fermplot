"""Response and artifact protocol refusal and control cadence."""

import io
import json
import os
import select
import threading
from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from time import monotonic
from types import SimpleNamespace

import pytest

from app.workers import artifact_supervisor, child_process, response_supervisor
from app.workers.child_process import FramedReader


@pytest.fixture(params=[response_supervisor, artifact_supervisor], ids=["response", "artifact"])
def worker(request, monkeypatch):
    module = request.param
    supervisor = object.__new__(response_supervisor.ResponseSupervisor)
    supervisor._consumer = (
        response_supervisor.response_consumer("/tmp", 1024)
        if module is response_supervisor else module.ARTIFACT_CONSUMER
    )
    supervisor._engine = object()
    supervisor._heartbeat_seconds = 0.1
    supervisor._lease_seconds = 3
    supervisor._stopping = threading.Event()
    supervisor._work_address_space_bytes = 1024**3
    supervisor._python = "python"
    supervisor._child_module = "unused"
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(response_supervisor, "database_now", lambda _db: now)
    claim = SimpleNamespace(
        as_dict=lambda: {}, wall_deadline_at=now + timedelta(seconds=10),
        sql_deadline_at=now + timedelta(seconds=5),
    )
    monkeypatch.setattr(response_supervisor, "Session", lambda *_: nullcontext(object()))
    monkeypatch.setattr(module, "Session", lambda *_: nullcontext(object()))
    monkeypatch.setattr(module, "bound_control_session", lambda *_: None)
    if module is artifact_supervisor:
        monkeypatch.setattr(module, "encode_claim", lambda _: {})
    return module, supervisor, claim


def _record_child_identity(monkeypatch, supervisor, recorded):
    consumer = replace(supervisor._consumer, record_child_identity=lambda *_, **__: recorded)
    monkeypatch.setattr(supervisor, "_consumer", consumer)


@pytest.fixture
def child_pipe():
    output_read, output_write = os.pipe()
    exit_read, exit_write = os.pipe()
    handle = SimpleNamespace(fd=exit_read, pid=123, start_ticks=456, close=lambda: None)
    process = SimpleNamespace(
        pid=123, stdin=io.BytesIO(), stdout=SimpleNamespace(fileno=lambda: output_read),
        poll=lambda: 0, wait=lambda **_: 0,
    )
    try:
        yield process, handle, output_write
    finally:
        for descriptor in (output_read, output_write, exit_read, exit_write):
            os.close(descriptor)


@pytest.mark.parametrize("frame", [
    b"{",
    b"[]",
    b'{"outcome":"failed"}',
    b'{"outcome":"failed","code":3}',
    b'{"outcome":"other","code":"internal_error"}',
    b'{"outcome":"failed","code":"published"}',
    b'{"outcome":"published"}',
    b'{"outcome":"failed","code":"bad\\u0000code"}',
    b'{"outcome":"failed","code":"bad\\ud800code"}',
    b'{"outcome":"failed","code":"x","detail":NaN}',
])
def test_malformed_reports_still_finalize_after_containment(worker, child_pipe, monkeypatch, frame):
    module, supervisor, claim = worker
    process, handle, output_write = child_pipe
    os.write(output_write, b'{"pid":123,"start_ticks":456}\n' + frame + b"\n")
    monkeypatch.setattr(response_supervisor.subprocess, "Popen", lambda *_, **__: process)
    monkeypatch.setattr(response_supervisor.ChildHandle, "open", lambda *_: handle)
    _record_child_identity(monkeypatch, supervisor, True)
    monkeypatch.setattr(supervisor, "_control_poll", lambda *_: lambda: None)
    stops = []
    monkeypatch.setattr(supervisor, "_stop_backend", lambda _, *, terminate: stops.append(terminate) or True)
    final = []
    monkeypatch.setattr(supervisor, "_finalise", lambda *args: final.append(args))
    supervisor.run_attempt(claim)
    assert stops == [False, True]
    assert final == [(claim, None, "internal_error", True, True)]
    assert process.stdin.getvalue().endswith(b"GO\n")


@pytest.mark.parametrize("identity,recorded,expected", [
    ({"pid":124,"start_ticks":456}, True, "child_identity_mismatch"),
    ({"pid":123,"start_ticks":457}, True, "child_identity_mismatch"),
    ({"pid":123,"start_ticks":456}, False, "lease_lost"),
    ([], True, "child_start_failed"),
])
def test_startup_refusal_never_sends_go(worker, child_pipe, monkeypatch, identity, recorded, expected):
    module, supervisor, claim = worker
    process, handle, output_write = child_pipe
    os.write(output_write, json.dumps(identity).encode() + b"\n")
    _record_child_identity(monkeypatch, supervisor, recorded)
    monkeypatch.setattr(supervisor, "_control_poll", lambda *_: lambda: None)
    assert supervisor._gate_and_monitor(process, handle, claim) == (None, expected)
    assert not process.stdin.getvalue().endswith(b"GO\n")


@pytest.mark.parametrize("seconds,expected", [(100,1030.0), (1.5,1001.5), (-1,1000.0)])
def test_startup_wait_never_renews_the_original_budget(worker, child_pipe, monkeypatch, seconds, expected):
    _, supervisor, claim = worker
    process, handle, _ = child_pipe
    monkeypatch.setattr(
        response_supervisor, "database_now",
        lambda _db: claim.wall_deadline_at - timedelta(seconds=seconds),
    )
    monkeypatch.setattr(response_supervisor, "monotonic", lambda: 1000.0)
    deadlines = []

    def read(_reader, *, deadline, **kwargs):
        deadlines.append(deadline)
        return None, "frame_deadline_exceeded"

    monkeypatch.setattr(FramedReader, "read", read)
    supervisor._gate_and_monitor(process, handle, claim)
    assert deadlines == [expected]


def test_partial_frames_keep_sql_and_heartbeat_checks_active(worker, child_pipe, monkeypatch):
    module, supervisor, claim = worker
    process, handle, output_write = child_pipe
    os.write(output_write, b"partial")
    clock = [1000.0]

    def wait(readers, writers, errors, timeout):
        clock[0] += timeout
        return select.select(readers, writers, errors, 0)

    monkeypatch.setattr(response_supervisor, "monotonic", lambda: clock[0])
    monkeypatch.setattr(child_process, "monotonic", lambda: clock[0])
    monkeypatch.setattr(child_process, "select", SimpleNamespace(select=wait))
    monkeypatch.setattr(response_supervisor, "TERMINATE_GRACE_SECONDS", 0.5)
    supervisor._heartbeat_seconds = 0.125
    stops, heartbeats = [], []
    monkeypatch.setattr(
        supervisor, "_stop_backend",
        lambda _, *, terminate: stops.append((clock[0], terminate)) or terminate,
    )
    monkeypatch.setattr(
        module, "heartbeat_attempt", lambda *_, **__: heartbeats.append(clock[0]) or True
    )
    if module is artifact_supervisor:
        monkeypatch.setattr(module, "attempt_refused", lambda *_: None)
    assert supervisor._monitor(
        FramedReader(process.stdout.fileno()), handle, deadline=1001.0,
        poll=supervisor._control_poll(claim, 1001.0, 1000.0),
    ) == (None, "deadline_exceeded")
    assert stops == [(1000.0, False), (1000.5, True)]
    assert heartbeats == [1000.0, 1000.125, 1000.25, 1000.375, 1000.5, 1000.625, 1000.75, 1000.875]


@pytest.mark.parametrize(("remaining", "expected"), [(0.0, "deadline_exceeded"), (60.0, "internal_error")])
def test_a_child_that_exits_without_a_report_is_recorded_by_the_original_deadline(
    worker, monkeypatch, remaining, expected
):
    """The child's wall timer can end it before the supervisor's read reaches the deadline."""
    _, supervisor, _ = worker
    recorded = []
    monkeypatch.setattr(FramedReader, "read", lambda *_a, **_k: (None, None))
    monkeypatch.setattr(response_supervisor, "Session", lambda *_: nullcontext(SimpleNamespace(commit=lambda: None)))
    consumer = replace(
        supervisor._consumer,
        finalize=lambda _db, _claimed, **kw: recorded.append(kw["code"]) or "failed",
        lapse=lambda *_: None,
    )
    monkeypatch.setattr(supervisor, "_consumer", consumer)
    report, refusal = supervisor._monitor(
        FramedReader(0), SimpleNamespace(fd=1), deadline=monotonic() + remaining, poll=lambda: None
    )
    supervisor._finalise(SimpleNamespace(attempt_id=1, token="t"), report, refusal, True, True)
    assert recorded == [expected]


def test_finished_attempt_heartbeat_keeps_domain_refusal_semantics(worker, monkeypatch):
    module, supervisor, claim = worker
    heartbeats = []
    monkeypatch.setattr(module, "heartbeat_attempt", lambda *_, **__: heartbeats.append(1) or False)
    if module is response_supervisor:
        monkeypatch.setattr(module, "_refusal_reason", lambda *_: None)
    else:
        monkeypatch.setattr(module, "attempt_refused", lambda *_: None)
    supervisor._heartbeat_seconds = 0
    poll = supervisor._control_poll(claim, monotonic() + 1, monotonic() + 5)
    if module is response_supervisor:
        assert poll() is None
        assert poll() is None
    else:
        assert poll() == "lease_expired"
    assert len(heartbeats) == 1


def test_coalesced_identity_and_valid_report_share_one_reader(worker, child_pipe, monkeypatch):
    module, supervisor, claim = worker
    process, handle, output_write = child_pipe
    report = {"outcome": "published"}
    if module is response_supervisor:
        report["pointer_advanced"] = True
    else:
        report["materialization_id"] = "00000000-0000-0000-0000-000000000001"
    os.write(output_write, b'{"pid":123,"start_ticks":456}\n' + json.dumps(report).encode() + b"\ntrailing")
    _record_child_identity(monkeypatch, supervisor, True)
    monkeypatch.setattr(supervisor, "_control_poll", lambda *_: lambda: None)
    assert supervisor._gate_and_monitor(process, handle, claim) == (report, None)
    assert process.stdin.getvalue().endswith(b"GO\n")


def test_artifact_cancel_read_has_a_new_transaction_bound(monkeypatch):
    module = artifact_supervisor
    supervisor = object.__new__(response_supervisor.ResponseSupervisor)
    supervisor._consumer = module.ARTIFACT_CONSUMER
    supervisor._engine = object()
    supervisor._heartbeat_seconds = 0.1
    supervisor._lease_seconds = 3
    supervisor._stopping = threading.Event()
    claim = SimpleNamespace()
    monkeypatch.setattr(module, "Session", lambda *_: nullcontext(object()))
    calls = []
    monkeypatch.setattr(module, "heartbeat_attempt", lambda *_, **__: calls.append("heartbeat") or True)
    monkeypatch.setattr(module, "bound_control_session", lambda *_: calls.append("bound"))
    monkeypatch.setattr(module, "attempt_refused", lambda *_: calls.append("refusal") or "cancelled")
    assert supervisor._control_poll(claim, monotonic() + 1, monotonic() + 5)() == "cancelled"
    assert calls == ["heartbeat", "bound", "refusal"]


@pytest.mark.parametrize("code,detail", [
    ("storage_refused", {"null\x00key": 1}),
    ("storage_refused", {"nested": ["null\x00value"]}),
    ("storage_refused", {"nested": ["\ud800"]}),
    ("cap_not_applied", None),
    ("preparation_refused", {"unit": "g/L"}),
])
def test_response_reports_refuse_unstorable_text_and_undeclared_codes(child_pipe, code, detail):
    supervisor = object.__new__(response_supervisor.ResponseSupervisor)
    supervisor._consumer = response_supervisor.response_consumer("/tmp", 1024)
    supervisor._heartbeat_seconds = 0.1
    process, handle, output_write = child_pipe
    report = {"outcome": "failed", "code": code, "detail": detail}
    os.write(output_write, json.dumps(report).encode() + b"\n")
    assert supervisor._monitor(
        FramedReader(process.stdout.fileno()), handle, deadline=monotonic() + 1,
        poll=lambda: None,
    ) == (None, "internal_error")


def test_response_details_preserve_unicode_and_literal_escape_text(child_pipe):
    supervisor = object.__new__(response_supervisor.ResponseSupervisor)
    supervisor._consumer = response_supervisor.response_consumer("/tmp", 1024)
    supervisor._heartbeat_seconds = 0.1
    process, handle, output_write = child_pipe
    report = {"outcome": "failed", "code": "storage_refused", "detail": {"unit": "µg", "text": r"\u0000"}}
    os.write(output_write, json.dumps(report).encode() + b"\n")
    assert supervisor._monitor(
        FramedReader(process.stdout.fileno()), handle, deadline=monotonic() + 1,
        poll=lambda: None,
    ) == (report, None)
