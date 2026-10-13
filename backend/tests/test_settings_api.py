"""Tests for system settings endpoints."""

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import AuditLog

pytestmark = pytest.mark.integration


@pytest.fixture
def admin_client(requires_postgres, api_client, principal_factory):
    admin = principal_factory(
        display_name="Platform Admin", principal_type="user", platform_roles=["admin"]
    )
    return api_client(principal=admin)


def _setting_audit_rows():
    with SessionLocal() as db:
        return db.scalars(
            select(AuditLog).where(AuditLog.target_type == "system_setting")
        ).all()


def test_update_setting_records_the_admin_and_previous_value(admin_client):
    response = admin_client.put(
        "/api/settings/default_timezone", json={"value": "Europe/Berlin"}
    )

    assert response.status_code == 200, response.text
    (row,) = _setting_audit_rows()
    assert row.actor == "Platform Admin"
    assert row.action == "update"
    assert row.target_id == "default_timezone"
    assert row.workspace_id is None
    assert row.request_id == response.headers["X-Request-ID"]
    assert row.before_json == {"value": "UTC"}
    assert row.after_json == {"value": "Europe/Berlin"}


def test_update_of_unknown_setting_records_no_audit_row(admin_client):
    response = admin_client.put("/api/settings/no_such_setting", json={"value": 1})

    assert response.status_code == 404
    assert _setting_audit_rows() == []
