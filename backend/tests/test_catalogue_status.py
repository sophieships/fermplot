"""The catalogue status reports whether the active pilot plan still admits work."""

import pytest

from tests.response_fixtures import _activate_plan
from tests.response_fixtures import (
    responses as responses,
)

pytestmark = pytest.mark.integration


def _pilot_plan(client) -> str:
    response = client.get("/api/catalogue-status")
    assert response.status_code == 200, response.text
    return response.json()["pilot_plan"]


def test_an_active_plan_of_an_earlier_schema_reads_stale(responses, monkeypatch):
    client, engine, _, catalogue = responses
    _activate_plan(engine, catalogue)

    monkeypatch.setattr("app.services.pilot_catalogue_plans.PLAN_SCHEMA_VERSION", 3)

    assert _pilot_plan(client) == "stale"


def test_catalogue_status_reports_a_pending_first_system_sweep(responses):
    client, _, _, _ = responses
    response = client.get("/api/catalogue-status")
    assert response.status_code == 200, response.text
    assert response.json()["recompute"] == {
        "status": "sweeping",
        "generation": None,
        "pending_experiments": 0,
        "pending_cells": 0,
        "failed_cells": 0,
        "blocked_reason": None,
    }
