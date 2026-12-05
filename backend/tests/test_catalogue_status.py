"""The catalogue status reports whether the active pilot plan still admits work."""

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from tests.response_fixtures import _activate_plan
from tests.response_fixtures import (
    responses as responses,
)

pytestmark = pytest.mark.integration


def _pilot_plan(client) -> str:
    response = client.get("/api/catalogue-status")
    assert response.status_code == 200, response.text
    return response.json()["pilot_plan"]


def test_the_active_plan_reads_current_until_the_catalogue_epoch_moves(responses):
    client, engine, _, catalogue = responses
    assert _pilot_plan(client) == "none"

    _activate_plan(engine, catalogue)
    assert _pilot_plan(client) == "current"

    with Session(engine) as db:
        db.execute(text("UPDATE units SET id = id WHERE false"))
        db.commit()
    assert _pilot_plan(client) == "stale"

    _activate_plan(engine, catalogue)
    assert _pilot_plan(client) == "stale"

    _activate_plan(engine, catalogue, rationale="Reviewed again after the catalogue changed")
    assert _pilot_plan(client) == "current"


def test_an_active_plan_of_an_earlier_schema_reads_stale(responses, monkeypatch):
    client, engine, _, catalogue = responses
    _activate_plan(engine, catalogue)

    monkeypatch.setattr("app.services.pilot_catalogue_plans.PLAN_SCHEMA_VERSION", 3)

    assert _pilot_plan(client) == "stale"
