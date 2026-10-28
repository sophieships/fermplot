"""A setting update re-checks live platform authority and holds it until commit (#1355)."""

from datetime import datetime, timedelta, timezone
from time import sleep

import pytest
from sqlalchemy import select

from app.api.endpoints import settings as settings_endpoint
from app.core.authorization import require_platform_admin
from app.db.database import SessionLocal
from app.models.domain import AuditLog
from app.models.settings import SystemSetting
from tests.factories.platform_admins import commit_platform_admin
from tests.platform_route_support import (
    ADMIN_REQUIRED,
    REVOKED,
    Race,
    admit_then_revoke,
    before_call,
    refusal,
    revocation,
)

pytestmark = [pytest.mark.integration, pytest.mark.core]

_TIMEZONE = "/api/settings/default_timezone"


def _committed() -> tuple:
    with SessionLocal() as db:
        return (
            db.get(SystemSetting, "default_timezone").value,
            db.query(AuditLog).filter(AuditLog.target_type == "system_setting").count(),
        )


@pytest.mark.parametrize(
    "human, kind, expected",
    [
        (True, "deactivated", REVOKED),
        (True, "session_revoked", REVOKED),
        (False, "deactivated", REVOKED),
        (False, "grant_removed", ADMIN_REQUIRED),
    ],
    ids=["user_deactivated", "session_revoked", "service_deactivated", "grant_removed"],
)
def test_setting_update_is_refused_when_platform_authority_is_removed_before_commit(
    requires_postgres, api_client, human, kind, expected
):
    admin = commit_platform_admin("Platform Admin", human=human)
    client = api_client(principal=admin, overrides={require_platform_admin: admit_then_revoke(kind)})

    response = client.put(_TIMEZONE, json={"value": "Europe/Berlin"})

    assert refusal(response) == expected
    assert _committed() == ("UTC", 0)


@pytest.mark.parametrize(
    "kind", ["deactivated", "session_revoked", "grant_removed"], ids=["identity", "session", "grant"]
)
def test_setting_update_holds_platform_authority_until_commit(
    requires_postgres, api_client, monkeypatch, kind
):
    admin = commit_platform_admin("Platform Admin", human=True)
    race = Race(
        revocation(kind, admin),
        lambda db: db.scalar(
            select(SystemSetting.value).where(SystemSetting.key == "default_timezone")
        ),
    )
    before_call(monkeypatch, settings_endpoint, "log_event", race.start_and_wait_blocked)

    response = api_client(principal=admin).put(_TIMEZONE, json={"value": "Europe/Berlin"})
    race.join()

    assert response.status_code == 200, response.text
    assert race.observed == "Europe/Berlin"
    assert _committed() == ("Europe/Berlin", 1)


def test_setting_update_with_a_session_expiring_mid_command_commits_nothing(
    requires_postgres, api_client, monkeypatch
):
    admin = commit_platform_admin("Platform Admin", human=True)
    expiring = admin.model_copy(
        update={"credential_expires_at": datetime.now(timezone.utc) + timedelta(milliseconds=300)}
    )
    before_call(monkeypatch, settings_endpoint, "log_event", lambda: sleep(0.5))

    response = api_client(principal=expiring).put(_TIMEZONE, json={"value": "Europe/Berlin"})

    assert refusal(response) == REVOKED
    assert _committed() == ("UTC", 0)
