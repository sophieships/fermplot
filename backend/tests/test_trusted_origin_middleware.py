"""Tests for the origin check applied to every unsafe method (#515)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.origins import untrusted_origin_reason
from app.main import cors_origins

pytestmark = pytest.mark.usefixtures("jwt_session_mode")

# A mutating route on a router that never declared the origin dependency.
UNSAFE_ROUTE = "/api/metrics"


@pytest.fixture
def client(api_client):
    return api_client()


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
def test_unsafe_methods_refuse_a_cross_origin_browser_request(client: TestClient, method: str):
    response = client.request(
        method.upper(), UNSAFE_ROUTE, json={}, headers={"Origin": "https://evil.example"}
    )

    assert response.status_code == 403
    assert response.json()["detail"] == {"code": "untrusted_origin"}


def test_an_opaque_origin_is_refused_on_any_unsafe_route(client: TestClient):
    response = client.post("/api/runs", json={}, headers={"Origin": "null"})

    assert response.status_code == 403
    assert response.json()["detail"] == {"code": "untrusted_origin"}


@pytest.mark.core
def test_a_blank_origin_is_refused_even_with_a_trusted_referer(client: TestClient):
    response = client.post(
        UNSAFE_ROUTE, json={}, headers={"Origin": "", "Referer": "http://testserver/runs"}
    )

    assert response.status_code == 403
    assert response.json() == {"detail": {"code": "untrusted_origin"}}


@pytest.mark.parametrize(
    ("headers", "warning"),
    [
        pytest.param(
            {"Referer": "https://example.test/invite/accept?token=abc123"},
            "Refused a request to /api/metrics: cross-origin request",
            id="cross-origin-referer",
        ),
        pytest.param(
            {"Referer": "/invite/accept?token=abc123"},
            "Refused a request to /api/metrics: "
            "it declared a browsing context with no readable origin",
            id="unreadable-referer",
        ),
        pytest.param(
            {"Origin": "https://abc123.example"},
            "Refused a request to /api/metrics: cross-origin request",
            id="cross-origin-header",
        ),
    ],
)
def test_origin_refusal_logs_one_warning_without_header_values(
    client: TestClient,
    caplog: pytest.LogCaptureFixture,
    headers: dict[str, str],
    warning: str,
):
    with caplog.at_level("DEBUG"):
        response = client.post(UNSAFE_ROUTE, json={}, headers=headers)

    assert response.status_code == 403
    assert response.json() == {"detail": {"code": "untrusted_origin"}}
    assert "abc123" not in caplog.text
    assert [
        (record.levelname, record.getMessage())
        for record in caplog.records
        if record.name == "app.middleware.trusted_origin"
    ] == [("WARNING", warning)]


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param({"Origin": "http://testserver"}, id="the_deployments_own_origin"),
        pytest.param({"Origin": "https://app.example"}, id="a_configured_frontend"),
        pytest.param({"Referer": "http://testserver/runs?page=2"}, id="a_page_of_this_deployment"),
        pytest.param({}, id="no_declared_origin"),
    ],
)
def test_a_trusted_caller_passes_the_check(client: TestClient, headers: dict[str, str]):
    response = client.post(UNSAFE_ROUTE, json={}, headers=headers)

    # Not 403: whatever the route answers next (401 without a session here) is
    # the route's business, not this middleware's.
    assert response.status_code != 403
    assert response.status_code == 401


def test_safe_methods_are_not_checked(client: TestClient):
    response = client.get("/api/metrics", headers={"Origin": "https://evil.example"})

    assert response.status_code != 403
    assert response.status_code == 401


def test_preflight_still_reaches_cors(client: TestClient):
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
    response = client.post(
        UNSAFE_ROUTE,
        json={},
        headers={"Origin": "https://evil.example"},
    )

    assert response.status_code == 403
    assert "access-control-allow-origin" not in response.headers


@pytest.mark.core
def test_a_request_for_another_host_name_is_refused(client: TestClient):
    response = client.get("/api/metrics", headers={"Host": "evil.example:8100"})

    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


def test_a_request_for_the_local_dev_host_reaches_the_route(client: TestClient):
    response = client.get("/api/metrics", headers={"Host": "127.0.0.1:8100"})

    assert response.status_code == 401


@pytest.mark.parametrize(
    ("hosts", "reason"),
    [
        pytest.param({"evil.example"}, None, id="allowed-host"),
        pytest.param({"localhost"}, "cross-origin request", id="other-host"),
    ],
)
def test_the_own_origin_counts_only_for_an_allowed_host(http_request, hosts, reason):
    request = http_request(
        "POST",
        headers=[(b"host", b"evil.example"), (b"origin", b"http://evil.example")],
    )

    assert untrusted_origin_reason(request, hosts) == reason
