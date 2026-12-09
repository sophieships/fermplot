"""Tests for the request metadata AuditContextMiddleware attaches."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import select
import shlex
import signal
import subprocess
import sys
from logging.handlers import BufferingHandler
from pathlib import Path
from uuid import UUID

import httpx2
import pytest
from fastapi import APIRouter, FastAPI, Request
from fastapi.testclient import TestClient
from httpx2 import ASGITransport, AsyncClient
from starlette.responses import PlainTextResponse
from starlette.types import Message, Receive, Scope, Send

from app.core.request_logging import RequestIdFilter, configured_formatter
from app.middleware import AuditContextMiddleware
from tests.mcp_fixtures import live_api

logger = logging.getLogger(__name__)


def _client() -> TestClient:
    app = FastAPI()
    app.add_middleware(AuditContextMiddleware)

    @app.get("/whoami")
    async def whoami(request: Request) -> dict[str, str]:
        logger.warning("Handling whoami")
        return {
            "client_ip": request.state.client_ip,
            "user_agent": request.state.user_agent,
            "request_id": request.state.request_id,
        }

    return TestClient(app)


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param(
            {"X-Real-IP": "203.0.113.9", "X-Forwarded-For": "198.51.100.1, 203.0.113.9"},
            id="real_ip_header",
        ),
        pytest.param({"X-Forwarded-For": "198.51.100.1, 203.0.113.9"}, id="nearest_forwarded_hop"),
    ],
)
def test_client_ip_comes_from_the_proxy_headers(headers: dict[str, str]):
    response = _client().get("/whoami", headers=headers)

    assert response.status_code == 200
    assert response.json()["client_ip"] == "203.0.113.9"


def test_client_ip_is_the_socket_peer_without_proxy_headers():
    response = _client().get("/whoami", headers={"User-Agent": "suite/1.0"})

    body = response.json()
    assert body["client_ip"] == "testclient"
    assert body["user_agent"] == "suite/1.0"
    assert response.headers["X-Request-ID"] == body["request_id"]


@pytest.fixture
def request_logs(monkeypatch) -> BufferingHandler:
    handler = BufferingHandler(10)
    handler.addFilter(RequestIdFilter())
    monkeypatch.setattr(logging.getLogger(), "handlers", [handler])
    return handler


@pytest.mark.core
def test_handler_log_uses_the_response_request_id(request_logs: BufferingHandler):
    response = _client().get("/whoami")

    assert response.status_code == 200
    request_id = response.headers["X-Request-ID"]
    assert request_id
    record = next(
        record for record in request_logs.buffer if record.getMessage() == "Handling whoami"
    )
    assert record.request_id == request_id


def test_log_outside_request_has_an_empty_request_id(request_logs: BufferingHandler):
    logger.warning("Outside request")

    (record,) = request_logs.buffer
    assert record.request_id == ""


def test_json_request_line_has_only_the_server_log_fields(monkeypatch, request_logs, caplog):
    monkeypatch.setenv("LOG_FORMAT", "json")
    caplog.set_level(logging.INFO, logger="app.core.access_log")
    request_logs.setFormatter(configured_formatter("%(message)s"))
    app = FastAPI()
    app.add_middleware(AuditContextMiddleware)
    router = APIRouter()

    @router.post("/probe/{account}", status_code=201)
    async def create_probe():
        return {"created": True}

    app.include_router(router, prefix="/api")
    response = TestClient(app).post(
        "/api/probe/person@example.test?token=private-query",
        json={"password": "private-body"},
        headers={
            "Cookie": "session=private-cookie",
            "User-Agent": "private-browser",
            "X-Real-IP": "203.0.113.2",
            "X-Request-ID": "client-supplied",
        },
    )

    (record,) = request_logs.buffer
    line = json.loads(request_logs.format(record))
    assert set(line) == {
        "time",
        "level",
        "logger",
        "message",
        "request_id",
        "method",
        "path",
        "status",
        "duration_ms",
    }
    assert response.status_code == line["status"] == 201
    assert line["path"] == "/api/probe/{account}"
    assert line["method"] == "POST"
    assert line["request_id"] == response.headers["X-Request-ID"]
    assert UUID(line["request_id"]).version == 4
    assert isinstance(line["duration_ms"], (int, float)) and line["duration_ms"] > 0


def test_json_exception_formats_on_one_line(monkeypatch, request_logs):
    monkeypatch.setenv("LOG_FORMAT", "json")
    request_logs.setFormatter(configured_formatter("%(message)s"))
    try:
        raise RuntimeError("Failed to start")
    except RuntimeError:
        logger.exception("Worker\nfailed")

    (record,) = request_logs.buffer
    (line,) = request_logs.format(record).splitlines()
    payload = json.loads(line)
    assert payload["message"] == "Worker\nfailed"
    assert payload["logger"] == __name__
    assert payload["level"] == "ERROR"
    assert payload["request_id"] == ""
    assert "Traceback (most recent call last)" in payload["traceback"]
    assert "RuntimeError: Failed to start" in payload["traceback"]


def test_task_scheduled_by_the_final_send_has_no_request_id(request_logs: BufferingHandler):
    async def next_request_task():
        logger.warning("Next request task")

    async def transport(scope: Scope, receive: Receive, send: Send):
        async def send_and_schedule_next_request(message: Message):
            if message["type"] == "http.response.start":
                logger.warning("Starting first response")
            elif message["type"] == "http.response.body":
                await asyncio.create_task(next_request_task())
            await send(message)

        middleware = AuditContextMiddleware(PlainTextResponse("OK"))
        await middleware(scope, receive, send_and_schedule_next_request)

    response = TestClient(transport).get("/")

    assert response.text == "OK"
    assert [(record.getMessage(), record.request_id) for record in request_logs.buffer] == [
        ("Starting first response", response.headers["X-Request-ID"]),
        ("Next request task", ""),
    ]


async def test_detached_task_and_thread_lose_the_request_id(request_logs: BufferingHandler):
    app = FastAPI()
    app.add_middleware(AuditContextMiddleware)
    response_finished = asyncio.Event()
    task: asyncio.Task[None] | None = None

    async def detached_work():
        await response_finished.wait()
        logger.warning("Detached task")
        await asyncio.to_thread(logger.warning, "Detached thread")

    @app.get("/")
    async def respond():
        nonlocal task
        task = asyncio.create_task(detached_work())
        return {"status": "ok"}

    async with AsyncClient(transport=ASGITransport(app), base_url="http://testserver") as client:
        assert (await client.get("/")).status_code == 200
        assert task is not None
        response_finished.set()
        await asyncio.wait_for(task, timeout=5)

    assert [(record.getMessage(), record.request_id) for record in request_logs.buffer] == [
        ("Detached task", ""),
        ("Detached thread", ""),
    ]


def test_unhandled_error_response_uses_the_handler_request_id(
    monkeypatch,
    request_logs: BufferingHandler,
):
    from app.main import app

    monkeypatch.setattr(app.router, "routes", list(app.router.routes))

    @app.get("/test-unhandled-error")
    async def fail():
        logger.warning("Before unhandled error")
        raise RuntimeError("Unhandled test error")

    async def transport(scope: Scope, receive: Receive, send: Send):
        async def log_response_status(message: Message):
            if message["type"] == "http.response.start":
                logger.warning("Sending response %d", message["status"])
            await send(message)

        await app(scope, receive, log_response_status)

    response = TestClient(transport, raise_server_exceptions=False).get("/test-unhandled-error")

    assert response.status_code == 500
    assert response.text == "Internal Server Error"
    request_id = response.headers["X-Request-ID"]
    assert [(record.getMessage(), record.request_id) for record in request_logs.buffer] == [
        ("Before unhandled error", request_id),
        ("Sending response 500", request_id),
    ]


def test_uvicorn_writes_one_json_traceback_with_the_request_id(monkeypatch, request_logs):
    monkeypatch.setenv("LOG_FORMAT", "json")
    server_logger = logging.getLogger("uvicorn")
    monkeypatch.setattr(server_logger, "propagate", True)
    monkeypatch.setattr(server_logger, "handlers", [])
    request_logs.setFormatter(configured_formatter("%(message)s"))
    app = FastAPI()

    @app.get("/fail")
    async def fail():
        raise RuntimeError("Unhandled route failure")

    with live_api(AuditContextMiddleware(app), log_config=None) as origin:
        response = httpx2.get(f"{origin}/fail")

    assert response.status_code == 500
    (payload,) = [
        json.loads(request_logs.format(record))
        for record in request_logs.buffer
        if record.levelno == logging.ERROR
    ]
    assert payload["logger"] == "uvicorn.error"
    assert payload["message"].strip() == "Exception in ASGI application"
    assert payload["request_id"] == response.headers["X-Request-ID"]
    assert "RuntimeError: Unhandled route failure" in payload["traceback"]


@pytest.mark.parametrize("log_format", ["text", "json"])
def test_documented_reload_command_logs_an_empty_request_id(tmp_path: Path, log_format: str):
    backend = Path(__file__).resolve().parents[1]
    launch = next(
        line
        for line in (backend / "README.md").read_text(encoding="utf-8").splitlines()
        if line.startswith("uv run uvicorn ")
    )
    args = shlex.split(launch)[2:]
    args[args.index("--port") + 1] = "0"
    with subprocess.Popen(
        [sys.executable, "-m", *args, "--reload-dir", str(tmp_path), "--lifespan", "off"],
        cwd=backend,
        env={**os.environ, "LOG_FORMAT": log_format},
        stderr=subprocess.PIPE,
        start_new_session=True,
        bufsize=0,
    ) as reloader:
        try:
            assert reloader.stderr is not None
            for _ in range(10):
                assert select.select([reloader.stderr], [], [], 10)[0], "No Uvicorn log output"
                line = reloader.stderr.readline().decode().rstrip()
                assert line, f"Reloader exited with code {reloader.poll()}"
                if "Started reloader process" in line:
                    if log_format == "json":
                        assert json.loads(line)["request_id"] == ""
                    else:
                        assert line.endswith(" request_id="), line
                    break
            else:
                pytest.fail("Uvicorn omitted the reloader startup log")
        finally:
            if reloader.poll() is None:
                os.killpg(reloader.pid, signal.SIGKILL)
