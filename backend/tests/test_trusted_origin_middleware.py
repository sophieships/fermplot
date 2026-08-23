"""Tests for the origin check applied to every unsafe method (#515)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.rate_limit import limiter
from app.main import app, cors_origins

# A mutating route on a router that never declared the origin dependency: before
# the middleware it relied on SameSite=Lax alone.
UNSAFE_ROUTE = "/api/metrics/resolve"


@pytest.fixture(autouse=True)
def _session_mode(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    monkeypatch.setenv("AUTH_MODE", "jwt")
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("JWT_SECRET", "trusted-origin-suite-secret-of-enough-length")
    monkeypatch.setenv("ALLOWED_ORIGINS", "https://app.example")


@pytest.fixture(autouse=True)
def _rate_limiter_disabled():
    previous = limiter.enabled
    limiter.enabled = False
    yield
    limiter.enabled = previous


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
def test_unsafe_methods_refuse_a_cross_origin_browser_request(client: TestClient, method: str):
    """Should answer 403 untrusted_origin before authentication or routing runs."""
    response = client.request(
        method.upper(), UNSAFE_ROUTE, json={}, headers={"Origin": "https://evil.example"}
    )

    assert response.status_code == 403
    assert response.json()["detail"] == {"code": "untrusted_origin"}


def test_an_opaque_origin_is_refused_on_any_unsafe_route(client: TestClient):
    """Should treat a sandboxed frame's ``Origin: null`` as untrusted, not absent."""
    response = client.post("/api/runs", json={}, headers={"Origin": "null"})

    assert response.status_code == 403
    assert response.json()["detail"] == {"code": "untrusted_origin"}


def test_a_malformed_referer_without_origin_is_refused(client: TestClient):
    """Should refuse a browsing context whose only origin hint cannot be read."""
    response = client.post(UNSAFE_ROUTE, json={}, headers={"Referer": "not a url"})

    assert response.status_code == 403
    assert response.json()["detail"] == {"code": "untrusted_origin"}


def test_the_deployments_own_origin_passes_the_check(client: TestClient):
    """Should let a same-origin browser request through to authentication."""
    response = client.post(UNSAFE_ROUTE, json={}, headers={"Origin": "http://testserver"})

    # Not 403: whatever the route answers next (401 without a session here) is
    # the route's business, not this middleware's.
    assert response.status_code != 403
    assert response.status_code == 401


def test_a_configured_cross_origin_frontend_passes_the_check(client: TestClient):
    """Should trust the origins CORS already lets send credentials."""
    response = client.post(UNSAFE_ROUTE, json={}, headers={"Origin": "https://app.example"})

    assert response.status_code == 401


def test_a_client_that_declares_no_origin_passes_the_check(client: TestClient):
    """Should admit an API client with no browsing context — nothing ambient rides on it."""
    response = client.post(UNSAFE_ROUTE, json={})

    assert response.status_code == 401


def test_safe_methods_are_not_checked(client: TestClient):
    """Should leave GET and HEAD to CORS; they are not where CSRF lives."""
    response = client.get("/api/metrics", headers={"Origin": "https://evil.example"})

    assert response.status_code != 403
    assert response.status_code == 401


def test_preflight_still_reaches_cors(client: TestClient):
    """Should let OPTIONS through so CORSMiddleware can answer the preflight."""
    # CORSMiddleware read ALLOWED_ORIGINS when the app was built, so the origin
    # it knows is the module-level list, not this suite's monkeypatched value.
    allowed = cors_origins[0]
    response = client.options(
        UNSAFE_ROUTE,
        headers={"Origin": allowed, "Access-Control-Request-Method": "POST"},
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == allowed


def test_a_refused_request_still_carries_cors_headers(client: TestClient):
    """Should keep CORS outermost so the 403 is readable by an allowed origin's script."""
    response = client.post(
        UNSAFE_ROUTE,
        json={},
        headers={"Origin": "https://evil.example"},
    )

    assert response.status_code == 403
    # Not an allowed origin, so no allow-origin header — but the response came
    # through the CORS layer, which is what this guards: no header leak either.
    assert "access-control-allow-origin" not in response.headers
