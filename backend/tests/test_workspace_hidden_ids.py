"""Malformed workspace route IDs answer the same refusal as hidden records."""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.seeds.runner import seed_development
from app.main import app

pytestmark = pytest.mark.core


@pytest.mark.integration
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/runs/abc/ingestions"),
        ("GET", "/api/ingestions/abc"),
        ("POST", "/api/ingestions/abc/retry"),
        ("POST", "/api/ingestions/abc/reprocess"),
        ("GET", "/api/data/normalized?run_id=abc"),
    ],
)
def test_malformed_ids_answer_the_generic_not_found(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    path: str,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
    finally:
        engine.dispose()

    with TestClient(app) as client:
        response = client.request(method, path, headers={"Idempotency-Key": str(uuid4())})

    assert response.status_code == 404, response.text
    assert response.json() == {"detail": {"code": "not_found"}}
