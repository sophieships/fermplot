"""Tests for the request metadata AuditContextMiddleware attaches."""

from __future__ import annotations

import logging
from logging.handlers import BufferingHandler

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.core.request_logging import configure_logging
from app.middleware import AuditContextMiddleware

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
    monkeypatch.setattr(logging.getLogger(), "handlers", [handler])
    configure_logging()
    return handler


@pytest.mark.core
def test_handler_log_uses_the_response_request_id(request_logs: BufferingHandler):
    response = _client().get("/whoami")

    assert response.status_code == 200
    request_id = response.headers["X-Request-ID"]
    assert request_id
    record = next(record for record in request_logs.buffer if record.getMessage() == "Handling whoami")
    assert record.request_id == request_id
    assert request_logs.format(record).endswith(f" Handling whoami request_id={request_id}")


def test_log_outside_request_has_an_empty_request_id(request_logs: BufferingHandler):
    logger.warning("Outside request")

    (record,) = request_logs.buffer
    assert record.request_id == ""
    assert request_logs.format(record).endswith(" Outside request request_id=")
