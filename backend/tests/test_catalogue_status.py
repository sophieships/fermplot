"""The catalogue status reports whether the active pilot plan still admits work."""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import AuditLog, PilotCatalogueRegistration
from tests.migration_fixtures import _alembic
from tests.response_fixtures import _activate_plan
from tests.response_fixtures import (
    responses as responses,
)

pytestmark = pytest.mark.integration


def _pilot_plan(client) -> str:
    response = client.get("/api/catalogue-status")
    assert response.status_code == 200, response.text
    return response.json()["pilot_plan"]


def test_upgrade_requires_reregistration_and_keeps_plan_history(responses, guarded_database):
    client, engine, _, catalogue = responses
    assert _pilot_plan(client) == "none"

    original_id = _activate_plan(engine, catalogue)
    assert _pilot_plan(client) == "current"

    previous = _alembic(guarded_database, "downgrade", "effects_artifacts_20261206")
    assert previous.returncode == 0, previous.stderr
    upgraded = _alembic(guarded_database, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr
    assert _pilot_plan(client) == "stale"

    refreshed_id = _activate_plan(engine, catalogue)
    assert _pilot_plan(client) == "current"
    assert refreshed_id != original_id
    assert _activate_plan(engine, catalogue) == refreshed_id

    with Session(engine) as db:
        original = db.get_one(PilotCatalogueRegistration, original_id)
        refreshed = db.get_one(PilotCatalogueRegistration, refreshed_id)
        assert refreshed.plan_digest == original.plan_digest
        assert refreshed.catalogue_digest == original.catalogue_digest
        assert refreshed.catalogue_epoch == original.catalogue_epoch + 1
        original_audit = db.get_one(AuditLog, original.audit_log_id)
        assert original_audit.after_json is not None
        assert original_audit.after_json["catalogue_epoch"] == str(original.catalogue_epoch)
        created, activated = db.scalars(
            select(AuditLog)
            .where(
                AuditLog.target_type == "pilot_catalogue_plan",
                AuditLog.target_id == str(refreshed_id),
            )
            .order_by(AuditLog.id)
        ).all()
        assert created.id == refreshed.audit_log_id
        assert created.action == "create"
        assert created.after_json is not None
        assert created.after_json["catalogue_epoch"] == str(refreshed.catalogue_epoch)
        assert activated.action == "update"
        assert activated.before_json == {
            "registration_id": str(original_id),
            "control_revision": "1",
        }
        assert activated.after_json is not None
        assert activated.after_json["registration_id"] == str(refreshed_id)
        assert activated.after_json["control_revision"] == "2"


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
