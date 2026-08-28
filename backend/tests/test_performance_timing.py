"""Tests for opt-in request timing and process-memory measurements."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.performance import (
    PerformanceTimingMiddleware,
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
    assert report["status_code"] == 200
    assert report["response_bytes"] == len(response.content)
    assert report["time_to_response_start_ms"] >= 0
    assert report["asgi_body_send_ms"] >= 0
    assert report["total_asgi_ms"] >= report["time_to_response_start_ms"]
    assert report["framework_encoding_residual_ms"] >= 0
    assert report["endpoint_phases"]["db_fetch"]["row_count"] == 2
    assert "private-id" not in str(report)
    assert "secret" not in str(report)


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
    monkeypatch.setenv("PERFORMANCE_TIMING_ENABLED", "true")
    timer = performance_phase("db_fetch")

    with pytest.raises(TypeError):
        timer.annotate(run_id="private")
