"""Tests for opt-in request timing and process-memory measurements."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.performance import (
    PerformanceTimingMiddleware,
    PerformanceTracker,
    _tracker,
    performance_phase,
    process_memory_bytes,
)


def _timed_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(PerformanceTimingMiddleware)

    @app.get("/things/{thing_id}")
    def thing(thing_id: str):
        with performance_phase("db_fetch") as phase:
            phase.annotate(row_count=2)
        with performance_phase("python_transform"):
            payload = {"thing_id": thing_id}
        with performance_phase("response_model_validation"):
            return payload

    return app


def test_performance_timing_is_disabled_by_default(monkeypatch, caplog):
    monkeypatch.delenv("PERFORMANCE_TIMING_ENABLED", raising=False)

    with caplog.at_level(logging.INFO, logger="app.core.performance"):
        response = TestClient(_timed_app()).get("/things/private-id?token=secret")

    assert response.status_code == 200
    assert not [record for record in caplog.records if hasattr(record, "performance")]


@pytest.mark.parametrize(
    ("configured_value", "expected_count"),
    [(None, "0"), ("false", "0"), ("true", "1")],
)
def test_application_installs_timing_middleware_only_when_enabled(
    configured_value,
    expected_count,
):
    environment = dict(os.environ)
    if configured_value is None:
        environment.pop("PERFORMANCE_TIMING_ENABLED", None)
    else:
        environment["PERFORMANCE_TIMING_ENABLED"] = configured_value
    command = (
        "from app.core.performance import PerformanceTimingMiddleware; "
        "from app.main import app; "
        "print(sum(item.cls is PerformanceTimingMiddleware for item in app.user_middleware))"
    )

    completed = subprocess.run(
        [sys.executable, "-c", command],
        cwd=Path(__file__).resolve().parents[1],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == expected_count


def test_performance_phase_is_shared_and_inert_when_disabled(monkeypatch):
    tracker_context = MagicMock()
    tracker_context.get.return_value = None
    enablement = MagicMock(side_effect=AssertionError("disabled phases must not parse the flag"))
    clock = MagicMock(side_effect=AssertionError("disabled phases must not read the clock"))
    monkeypatch.setattr("app.core.performance._tracker", tracker_context)
    monkeypatch.setattr("app.core.performance.performance_timing_enabled", enablement)
    monkeypatch.setattr("app.core.performance.time.perf_counter", clock)

    phase = performance_phase("db_fetch")
    tracker_context.get.assert_called_once_with()
    tracker_context.get.reset_mock()
    with phase as entered:
        entered.annotate(run_id="private", valid=False)
    phase.finish()
    another_phase = performance_phase("another_phase")

    assert entered is phase
    assert phase is another_phase
    assert not hasattr(phase, "metrics")
    tracker_context.get.assert_called_once_with()
    enablement.assert_not_called()
    clock.assert_not_called()


def test_performance_timing_uses_route_templates_and_sanitized_numeric_phases(
    monkeypatch,
    caplog,
):
    monkeypatch.setenv("PERFORMANCE_TIMING_ENABLED", "true")

    with caplog.at_level(logging.INFO, logger="app.core.performance"):
        response = TestClient(_timed_app()).get("/things/private-id?token=secret")

    record = next(record for record in caplog.records if hasattr(record, "performance"))
    report = record.performance
    assert json.loads(record.message) == report
    assert response.status_code == 200
    assert report["route"] == "/things/{thing_id}"
    assert report["response_started"] is True
    assert report["status_code"] == 200
    assert report["response_bytes"] == len(response.content)
    assert report["time_to_response_start_ms"] >= 0
    assert report["asgi_body_send_ms"] >= 0
    assert report["total_asgi_ms"] >= report["time_to_response_start_ms"]
    assert report["framework_encoding_residual_ms"] >= 0
    assert report["endpoint_phases"]["db_fetch"]["row_count"] == 2
    assert "private-id" not in str(report)
    assert "secret" not in str(report)


async def test_zero_origin_response_start_remains_observed(monkeypatch):
    monkeypatch.setenv("PERFORMANCE_TIMING_ENABLED", "true")
    clock = MagicMock(side_effect=[-0.001, 0.0, 0.001, 0.002, 0.003])
    log = MagicMock()
    monkeypatch.setattr("app.core.performance.time.perf_counter", clock)
    monkeypatch.setattr("app.core.performance.logger.info", log)

    async def app(_scope, _receive, send):
        await send({"type": "http.response.start", "status": 200})
        await send({"type": "http.response.body", "body": b"ok"})

    async def receive():
        return {"type": "http.request"}

    async def send(_message):
        pass

    await PerformanceTimingMiddleware(app)(
        {"type": "http", "method": "GET"}, receive, send
    )

    report = log.call_args.kwargs["extra"]["performance"]
    assert clock.call_count == 5
    assert report["response_started"] is True
    assert report["time_to_response_start_ms"] == 1.0


def test_performance_timing_marks_pre_response_exception_unobserved(monkeypatch, caplog):
    monkeypatch.setenv("PERFORMANCE_TIMING_ENABLED", "true")
    app = FastAPI()
    app.add_middleware(PerformanceTimingMiddleware)

    @app.get("/fail")
    def fail():
        with performance_phase("completed_phase"):
            pass
        raise RuntimeError("private application failure")

    with caplog.at_level(logging.INFO, logger="app.core.performance"):
        response = TestClient(app, raise_server_exceptions=False).get(
            "/fail?token=secret"
        )

    record = next(record for record in caplog.records if hasattr(record, "performance"))
    report = record.performance
    assert response.status_code == 500
    assert report["route"] == "/fail"
    assert report["response_started"] is False
    assert report["status_code"] is None
    assert report["response_bytes"] is None
    assert report["time_to_response_start_ms"] is None
    assert report["asgi_body_send_ms"] is None
    assert report["framework_encoding_residual_ms"] is None
    assert report["total_asgi_ms"] >= 0
    assert report["endpoint_phases"]["completed_phase"]["calls"] == 1
    assert "private application failure" not in str(report)
    assert "secret" not in str(report)


def test_performance_logging_does_not_mask_application_exception(monkeypatch):
    monkeypatch.setenv("PERFORMANCE_TIMING_ENABLED", "true")
    app = FastAPI()
    app.add_middleware(PerformanceTimingMiddleware)

    @app.get("/fail")
    def fail():
        raise RuntimeError("application failure")

    monkeypatch.setattr(
        "app.core.performance.logger.info",
        MagicMock(side_effect=ValueError("logging failure")),
    )

    with pytest.raises(RuntimeError, match="application failure"):
        TestClient(app).get("/fail")


def test_process_memory_converts_linux_pages_and_getrusage_kib(monkeypatch, tmp_path):
    statm = tmp_path / "statm"
    statm.write_text("100 7 0 0 0 0 0\n")
    monkeypatch.setattr(
        "app.core.performance.resource.getrusage",
        lambda _who: SimpleNamespace(ru_maxrss=11),
    )
    monkeypatch.setattr("app.core.performance.os.sysconf", lambda _name: 4096)

    memory = process_memory_bytes(platform="linux", proc_statm_path=statm)

    assert memory["process_rss_bytes"] == 7 * 4096
    assert memory["process_rss_source"] == "proc_self_statm_pages"
    assert memory["process_rss_high_water_bytes"] == 11 * 1024
    assert memory["process_rss_high_water_source"] == "getrusage_kib"


def test_process_memory_treats_macos_getrusage_as_bytes(monkeypatch):
    monkeypatch.setattr(
        "app.core.performance.resource.getrusage",
        lambda _who: SimpleNamespace(ru_maxrss=12345),
    )

    memory = process_memory_bytes(platform="darwin", proc_statm_path=Path("/missing"))

    assert memory["process_rss_bytes"] is None
    assert memory["process_rss_source"] == "unavailable"
    assert memory["process_rss_high_water_bytes"] == 12345
    assert memory["process_rss_high_water_source"] == "getrusage_bytes"


def test_performance_phase_rejects_private_string_annotations(monkeypatch):
    token = _tracker.set(PerformanceTracker())
    try:
        timer = performance_phase("db_fetch")

        with pytest.raises(TypeError):
            timer.annotate(run_id="private")
    finally:
        _tracker.reset(token)
