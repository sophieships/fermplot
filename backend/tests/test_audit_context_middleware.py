"""Tests for the request metadata AuditContextMiddleware attaches."""

from __future__ import annotations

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


def test_client_ip_prefers_the_proxys_real_ip_header():
    """Should record the visitor nginx vouched for, not the docker gateway peer."""
    response = _client().get(
        "/whoami",
        headers={"X-Real-IP": "203.0.113.9", "X-Forwarded-For": "198.51.100.1, 203.0.113.9"},
    )

    assert response.status_code == 200
    assert response.json()["client_ip"] == "203.0.113.9"


def test_client_ip_falls_back_to_the_nearest_forwarded_hop():
    """Should take the LAST X-Forwarded-For entry — the first is attacker-chosen."""
    response = _client().get(
        "/whoami", headers={"X-Forwarded-For": "198.51.100.1, 203.0.113.9"}
    )

    assert response.json()["client_ip"] == "203.0.113.9"


def test_client_ip_is_the_socket_peer_without_proxy_headers():
    """Should keep working for a direct connection (development, the test client)."""
    response = _client().get("/whoami", headers={"User-Agent": "suite/1.0"})

    body = response.json()
    assert body["client_ip"] == "testclient"
    assert body["user_agent"] == "suite/1.0"
    assert response.headers["X-Request-ID"] == body["request_id"]
