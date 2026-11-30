"""Browser reporting through the public application route."""

import json
from pathlib import Path

import pytest

from app.core.rate_limit import limiter
from app.core.request_logging import RequestIdFilter
from app.schemas.browser_errors import _PAGE_ROUTES

REPORTS = "/api/browser-errors"


@pytest.fixture
def report():
    return {
        "kind": "uncaught_error",
        "message": "private form value",
        "route": "/login",
        "browser_time": "2026-11-29T09:00:00Z",
    }


@pytest.mark.core
def test_logged_route_templates_cover_the_frontend_pages():
    app_dir = Path(__file__).resolve().parents[2] / "frontend" / "src" / "app"
    page_routes = set()
    for page in app_dir.rglob("page.tsx"):
        if not page.is_file():
            continue
        segments = [
            f"{{{segment[1:-1]}}}" if segment.startswith("[") and segment.endswith("]") else segment
            for segment in page.relative_to(app_dir).parent.parts
            if not (segment.startswith("(") and segment.endswith(")"))
        ]
        page_routes.add("/" + "/".join(segments))

    allowed_routes = set(_PAGE_ROUTES)
    assert allowed_routes == page_routes, (
        f"Missing from browser error route allowlist: {sorted(page_routes - allowed_routes)}\n"
        f"Extra in browser error route allowlist: {sorted(allowed_routes - page_routes)}"
    )


@pytest.mark.parametrize(
    ("page", "template"),
    [
        ("/invite/accept?token=abc123#private-fragment", "/invite/accept"),
        (
            "/data-library/source-profiles/private-id/batch?token=abc123",
            "/data-library/source-profiles/{id}/batch",
        ),
        ("https://app.example/private-path?token=abc123", "<unmatched>"),
    ],
)
def test_signed_out_report_logs_only_safe_fields_and_correlates_both_requests(
    client,
    jwt_session_mode,
    report,
    caplog,
    monkeypatch,
    page,
    template,
):
    monkeypatch.setattr(caplog.handler, "filters", [*caplog.handler.filters, RequestIdFilter()])
    response = client.post(
        REPORTS,
        json={
            **report,
            "kind": "api_error",
            "route": page,
            "http_status": 503,
            "failed_request_id": "550E8400-E29B-41D4-A716-446655440000",
        },
        headers={"Origin": "https://app.example"},
    )

    assert response.status_code == 204
    assert response.content == b""
    (record,) = caplog.records
    assert record.request_id == response.headers["X-Request-ID"]
    assert record.getMessage() == (
        f"Browser error kind=api_error route={template} http_status=503 "
        "failed_request_id=550e8400-e29b-41d4-a716-446655440000"
    )


@pytest.mark.parametrize(
    "invalid_fields",
    [
        {"formData": {"token": "abc123"}},
        {"kind": "private error label"},
        {"message": "x" * 501},
        {"route": "/" + "x" * 2048},
        {"http_status": "503"},
        {"http_status": 600},
        {"failed_request_id": "not-a-request-id"},
        {"browser_time": "12345"},
    ],
)
def test_invalid_report_is_rejected_without_echoing_or_logging(
    client, report, caplog, invalid_fields
):
    response = client.post(REPORTS, json={**report, **invalid_fields})

    assert response.status_code == 422
    assert response.json() == {"detail": {"code": "invalid_browser_error_report"}}
    assert not caplog.records


def test_oversized_report_is_refused_before_validation(client, report, caplog):
    body = json.dumps(report).encode() + b" " * 4096
    response = client.post(REPORTS, content=body, headers={"Content-Type": "application/json"})

    assert response.status_code == 413
    assert response.json() == {"detail": {"code": "browser_error_report_too_large"}}
    assert not caplog.records


def test_report_obeys_the_existing_origin_check(client, jwt_session_mode, report):
    response = client.post(REPORTS, json=report, headers={"Origin": "https://other.example"})

    assert response.status_code == 403
    assert response.json() == {"detail": {"code": "untrusted_origin"}}


def test_signed_out_report_rate_limit_is_per_client(client, report, monkeypatch):
    limiter.reset()
    monkeypatch.setattr(limiter, "enabled", True)
    statuses = [
        client.post(REPORTS, json=report, headers={"X-Real-IP": "203.0.113.3"}).status_code
        for _ in range(31)
    ]

    assert statuses[0] == 204
    assert statuses[-1] == 429
    assert (
        client.post(REPORTS, json=report, headers={"X-Real-IP": "203.0.113.4"}).status_code == 204
    )
