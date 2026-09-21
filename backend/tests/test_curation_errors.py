"""Tests for typed curation error HTTP mapping."""

from __future__ import annotations

import json
from types import SimpleNamespace
from uuid import uuid4


from app.main import app
from app.services.curation_errors import (
    CurationConflictError,
    CurationError,
    CurationNotFoundError,
    CurationValidationError,
    RemapMetricError,
)


def _mapped_response(http_request, exc: CurationError):
    handler = app.exception_handlers[CurationError]
    return handler(http_request("POST", "/api/curation/test"), exc)


def test_curation_not_found_error_preserves_legacy_detail(monkeypatch, http_request):
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "false")
    response = _mapped_response(http_request, CurationNotFoundError("Measurement", "m-1"))

    assert response.status_code == 404
    assert json.loads(response.body) == {"detail": "Measurement m-1 not found"}


def test_curation_not_found_error_is_generic_when_enforced(monkeypatch, http_request):
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    response = _mapped_response(http_request, CurationNotFoundError("Measurement", "m-1"))

    assert response.status_code == 404
    assert json.loads(response.body) == {"detail": {"code": "not_found"}}


def test_curation_validation_error_maps_to_422(http_request):
    response = _mapped_response(http_request, CurationValidationError("bad request"))

    assert response.status_code == 422
    assert json.loads(response.body) == {"detail": "bad request"}


def test_curation_conflict_error_maps_to_409(http_request):
    response = _mapped_response(http_request, CurationConflictError("already reversed"))

    assert response.status_code == 409
    assert json.loads(response.body) == {"detail": "already reversed"}


def test_remap_metric_error_preserves_failed_action_payload(http_request):
    action = SimpleNamespace(
        id=uuid4(),
        action_type="remap_metric",
        status="failed",
    )
    response = _mapped_response(http_request, RemapMetricError("reprocess failed", action))

    assert response.status_code == 500
    assert json.loads(response.body) == {
        "detail": {
            "code": "remap_metric_reprocess_failed",
            "message": "reprocess failed",
            "curation_action_id": str(action.id),
            "status": "failed",
        }
    }
