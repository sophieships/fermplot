"""Tests for typed curation error HTTP mapping."""

from __future__ import annotations

import json
from types import SimpleNamespace
from uuid import uuid4

from starlette.requests import Request

from app.main import app
from app.services.curation_errors import (
    CurationConflictError,
    CurationError,
    CurationNotFoundError,
    CurationValidationError,
    RemapMetricError,
)


def _request() -> Request:
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/curation/test",
        "headers": [],
        "query_string": b"",
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
        "scheme": "http",
    }
    return Request(scope)


def _mapped_response(exc: CurationError):
    handler = app.exception_handlers[CurationError]
    return handler(_request(), exc)


def test_curation_not_found_error_preserves_legacy_detail(monkeypatch):
    """Dormant workspace enforcement should preserve the old detail string."""
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "false")
    response = _mapped_response(CurationNotFoundError("Measurement", "m-1"))

    assert response.status_code == 404
    assert json.loads(response.body) == {"detail": "Measurement m-1 not found"}


def test_curation_not_found_error_is_generic_when_enforced(monkeypatch):
    """Enforced workspace routes should not enumerate hidden identifiers."""
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    response = _mapped_response(CurationNotFoundError("Measurement", "m-1"))

    assert response.status_code == 404
    assert json.loads(response.body) == {"detail": {"code": "not_found"}}


def test_curation_validation_error_maps_to_422():
    """Invalid curation requests should return validation status."""
    response = _mapped_response(CurationValidationError("bad request"))

    assert response.status_code == 422
    assert json.loads(response.body) == {"detail": "bad request"}


def test_curation_conflict_error_maps_to_409():
    """State conflicts should return conflict status."""
    response = _mapped_response(CurationConflictError("already reversed"))

    assert response.status_code == 409
    assert json.loads(response.body) == {"detail": "already reversed"}


def test_remap_metric_error_preserves_failed_action_payload():
    """Remap failures should keep their traceable action metadata response."""
    action = SimpleNamespace(
        id=uuid4(),
        action_type="remap_metric",
        status="failed",
    )
    response = _mapped_response(RemapMetricError("reprocess failed", action))

    assert response.status_code == 500
    assert json.loads(response.body) == {
        "detail": {
            "code": "remap_metric_reprocess_failed",
            "message": "reprocess failed",
            "curation_action_id": str(action.id),
            "status": "failed",
        }
    }
