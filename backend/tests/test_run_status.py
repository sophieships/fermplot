"""Run status validation at the API boundaries."""

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.schemas.runs import RunUpdate
from app.api.run_discovery import run_discovery_filters
from app.services.run_discovery import RunDiscoveryFilters


@pytest.mark.parametrize(
    ("status", "expected"),
    [("draft", "draft"), ("completed", "completed")],
)
def test_run_patch_serializes_each_writable_status(status, expected):
    update = RunUpdate.model_validate({"status": status})

    assert update.model_dump(mode="json", exclude_unset=True) == {"status": expected}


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
