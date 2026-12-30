"""Tests for system settings endpoints."""

import json

import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import DBAPIError

from app.db.database import SessionLocal
from app.models.domain import AuditLog, CommandReceipt, UserRole
from app.models.settings import SystemSetting
from tests.factories.platform_admins import commit_platform_admin

pytestmark = pytest.mark.integration

_TIMEZONE = "/api/settings/default_timezone"


@pytest.fixture
def admin_client(requires_postgres, api_client):
    return api_client(principal=commit_platform_admin("Platform Admin"))


def _setting_audit_rows():
    with SessionLocal() as db:
        return db.scalars(
            select(AuditLog).where(AuditLog.target_type == "system_setting").order_by(AuditLog.id)
        ).all()


def _stored(key="default_timezone"):
    with SessionLocal() as db:
        setting = db.get(SystemSetting, key)
        return None if setting is None else setting.value


def test_update_setting_returns_the_stored_value_and_description(admin_client):
    response = admin_client.put(_TIMEZONE, json={"value": "Europe/Berlin"})

    assert response.status_code == 200, response.text
    assert response.json() == {
        "key": "default_timezone",
        "value": "Europe/Berlin",
        "description": "Default timezone for data imports without timezone info",
    }
    default = admin_client.get("/api/settings/timezone/default")
    assert default.json() == {"timezone": "Europe/Berlin"}
    with SessionLocal() as db:
        assert db.query(CommandReceipt).count() == 0


def test_missing_default_timezone_uses_utc(admin_client):
    with SessionLocal() as db:
        db.execute(delete(SystemSetting).where(SystemSetting.key == "default_timezone"))
        db.commit()

    response = admin_client.get("/api/settings/timezone/default")
    assert response.status_code == 200, response.text
    assert response.json() == {"timezone": "UTC"}


def test_update_setting_records_the_admin_and_previous_value(requires_postgres, api_client):
    admin = commit_platform_admin("Platform Admin")

    response = api_client(principal=admin).put(_TIMEZONE, json={"value": "Europe/Berlin"})

    assert response.status_code == 200, response.text
    (row,) = _setting_audit_rows()
    assert row.actor == "Platform Admin"
    assert (row.principal_id, row.receipt_id) == (admin.id, None)
    assert row.action == "update"
    assert row.target_id == "default_timezone"
    assert row.workspace_id is None
    assert row.request_id == response.headers["X-Request-ID"]
    assert row.before_json == {"value": "UTC"}
    assert row.after_json == {"value": "Europe/Berlin"}


@pytest.mark.parametrize("value", ["x", 5, 1.5, True, {"a": [1]}, [1, "b"]])
def test_update_setting_round_trips_each_json_type(admin_client, value):
    response = admin_client.put(_TIMEZONE, json={"value": value})

    assert response.status_code == 200, response.text
    assert response.json()["value"] == value
    assert _stored() == value


def _updated_at():
    with SessionLocal() as db:
        return db.get_one(SystemSetting, "default_timezone").updated_at


def test_repeated_identical_update_writes_nothing(admin_client):
    first = admin_client.put(_TIMEZONE, json={"value": "Asia/Tokyo"})
    updated_at = _updated_at()
    second = admin_client.put(_TIMEZONE, json={"value": "Asia/Tokyo"})

    assert first.status_code == second.status_code == 200
    assert second.json() == first.json()
    assert _updated_at() == updated_at
    (row,) = _setting_audit_rows()
    assert row.before_json == {"value": "UTC"}


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (1, True),
        (True, 1),
        (0, False),
        (1, 1.0),
        (1.0, 1),
        (True, 1.0),
        ({"a": 1}, {"a": True}),
        ([0, {"b": 1}], [False, {"b": 1.0}]),
    ],
    ids=json.dumps,
)
def test_update_to_an_equal_value_of_another_json_type_is_stored(admin_client, old, new):
    assert admin_client.put(_TIMEZONE, json={"value": old}).status_code == 200

    response = admin_client.put(_TIMEZONE, json={"value": new})

    assert response.status_code == 200, response.text
    first, second = _setting_audit_rows()
    reads = {
        "response": response.json()["value"],
        "fresh read": admin_client.get(_TIMEZONE).json()["value"],
        "stored": _stored(),
    }
    # Compare encoded JSON: in Python 1 == True == 1.0.
    assert {name: json.dumps(value) for name, value in reads.items()} == dict.fromkeys(
        reads, json.dumps(new)
    )
    assert json.dumps(first.after_json) == json.dumps({"value": old})
    assert json.dumps(second.before_json) == json.dumps({"value": old})
    assert json.dumps(second.after_json) == json.dumps({"value": new})

    assert admin_client.put(_TIMEZONE, json={"value": new}).status_code == 200
    assert len(_setting_audit_rows()) == 2


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity", '{"a": [NaN]}', "[Infinity]"])
def test_update_setting_refuses_a_non_finite_number(admin_client, value):
    response = admin_client.put(
        _TIMEZONE,
        content=f'{{"value": {value}}}',
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 422, response.text
    assert _stored() == "UTC"
    assert _setting_audit_rows() == []


@pytest.mark.parametrize("method", ["get", "put"])
def test_unknown_setting_is_refused_with_setting_not_found(admin_client, method):
    response = admin_client.request(
        method.upper(), "/api/settings/no_such_setting", json={"value": 1}
    )

    assert response.status_code == 404
    assert response.json() == {"detail": {"code": "setting_not_found"}}
    assert _setting_audit_rows() == []
    assert _stored("no_such_setting") is None


def test_registered_non_admin_cannot_update_setting(requires_postgres, api_client):
    actor = commit_platform_admin("Former Admin")
    with SessionLocal() as db:
        db.execute(delete(UserRole).where(UserRole.user_id == actor.id))
        db.commit()
    non_admin = actor.model_copy(update={"roles": [], "platform_roles": []})

    response = api_client(principal=non_admin).put(_TIMEZONE, json={"value": "Europe/Berlin"})

    assert response.status_code == 403
    assert response.json() == {"detail": {"code": "platform_admin_required"}}
    assert _stored() == "UTC"
    assert _setting_audit_rows() == []


@pytest.mark.parametrize("strict", ["true", "false"], ids=["strict", "non-strict"])
def test_setting_update_whose_audit_fails_commits_nothing(
    admin_client, rejecting_audit, monkeypatch, strict
):
    if strict == "false":
        monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUDIT_STRICT", strict)
    with pytest.raises(DBAPIError, match="forced audit failure"):
        admin_client.put(_TIMEZONE, json={"value": "Europe/Berlin"})

    assert _stored() == "UTC"
    assert _setting_audit_rows() == []
