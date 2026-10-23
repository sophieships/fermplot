"""Run status validation and stored-value acceptance at the API boundaries."""

from datetime import datetime, timezone

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.schemas.runs import RunDetail, RunSummary, RunUpdate
from app.api.run_discovery import run_discovery_filters
from app.services.run_discovery import RunDiscoveryFilters


@pytest.mark.parametrize(
    ("status", "expected"),
    [("draft", "draft"), ("running", "running"), ("completed", "completed")],
)
def test_run_patch_serializes_each_writable_status(status, expected):
    update = RunUpdate.model_validate({"status": status})

    assert update.model_dump(mode="json", exclude_unset=True) == {"status": expected}


@pytest.mark.parametrize("model", [RunSummary, RunDetail])
def test_run_reads_preserve_a_legacy_stored_status(model):
    now = datetime(2026, 10, 22, tzinfo=timezone.utc)
    run = model.model_validate(
        {
            "id": "run-1",
            "name": "Legacy run",
            "status": "legacy-finished",
            "data_revision": 0,
            "catalog_fingerprint": "a" * 64,
            "created_at": now,
            "updated_at": now,
        }
    )

    assert run.model_dump(mode="json")["status"] == "legacy-finished"


def test_discovery_normalizes_arbitrary_status_filters():
    app = FastAPI()

    @app.get("/")
    def discover(filters: RunDiscoveryFilters = Depends(run_discovery_filters)):
        return filters.statuses

    with TestClient(app) as client:
        response = client.get(
            "/",
            params=[
                ("status", " legacy-finished "),
                ("status", "legacy-finished"),
                ("status", "completed"),
            ],
        )

    assert response.status_code == 200
    assert response.json() == ["legacy-finished", "completed"]
