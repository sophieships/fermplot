"""Malformed workspace route IDs answer the same refusal as hidden records."""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.main import app

pytestmark = pytest.mark.core


@pytest.mark.integration
def test_malformed_ids_answer_the_generic_not_found(development_db):
    requests = (
        ("GET", "/api/runs/abc/ingestions"),
        ("GET", "/api/ingestions/abc"),
        ("POST", "/api/ingestions/abc/retry"),
        ("POST", "/api/ingestions/abc/reprocess"),
        ("GET", "/api/data/normalized?run_id=abc"),
    )
    with TestClient(app) as client:
        for method, path in requests:
            payload = {"change_reason": "recalibration"} if path.endswith("/reprocess") else None
            response = client.request(
                method, path, headers={"Idempotency-Key": str(uuid4())}, json=payload
            )
            assert (response.status_code, response.json()) == (
                404,
                {"detail": {"code": "not_found"}},
            ), (method, path, response.text)
