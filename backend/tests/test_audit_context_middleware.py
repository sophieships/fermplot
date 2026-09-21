"""Tests for the request metadata AuditContextMiddleware attaches."""

from __future__ import annotations

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.middleware import AuditContextMiddleware


def _client() -> TestClient:
    app = FastAPI()
    app.add_middleware(AuditContextMiddleware)

    @app.get("/whoami")
    async def whoami(request: Request) -> dict[str, str]:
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
