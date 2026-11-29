"""Tests for typed curation error HTTP mapping."""

from __future__ import annotations

import json
from types import SimpleNamespace
from uuid import uuid4


from app.kernel.refusals import Refusal
from app.main import app
from app.services.curation_errors import (
    CurationConflictError,
    CurationError,
    CurationNotFoundError,
    CurationValidationError,
    RemapMetricError,
)
from app.services.upload_destination import UploadDestinationError


def _mapped_response(http_request, exc: CurationError):
    handler = app.exception_handlers[Refusal]
    return handler(http_request("POST", "/api/curation/test"), exc)


def test_curation_not_found_error_is_generic(http_request):
    response = _mapped_response(http_request, CurationNotFoundError("Measurement", "m-1"))

    assert response.status_code == 404
    assert json.loads(response.body) == {"detail": {"code": "not_found"}}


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


def test_a_curation_refusal_without_a_code_answers_a_coded_422(http_request):
    response = _mapped_response(http_request, CurationValidationError("at least one point"))

    assert response.status_code == 422
    assert json.loads(response.body) == {
        "detail": {"code": "invalid_curation_request", "message": "at least one point"}
    }


def test_a_coded_curation_refusal_answers_its_class_code(http_request):
    response = _mapped_response(
        http_request, UploadDestinationError("Upload destination is unavailable")
    )

    assert response.status_code == 422
    assert json.loads(response.body) == {
        "detail": {
            "code": "upload_destination_unavailable",
            "message": "Upload destination is unavailable",
        }
    }


def test_a_curation_conflict_answers_its_code_beside_its_message(http_request):
    response = _mapped_response(
        http_request, CurationConflictError("already reversed", "curation_action_not_applied")
    )

    assert response.status_code == 409
    assert json.loads(response.body) == {
        "detail": {"code": "curation_action_not_applied", "message": "already reversed"}
    }
