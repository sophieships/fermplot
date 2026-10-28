"""A unit edit re-checks live platform authority and holds it until commit (#1357)."""

from datetime import datetime, timedelta, timezone
from fractions import Fraction
from time import sleep

import pytest
from sqlalchemy import select

from app.api.endpoints import units as units_endpoint
from app.core.authorization import require_platform_admin
from app.models.domain import Unit
from tests.factories.catalogue_units import create_unit, unit_state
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


@pytest.fixture
def unit(requires_postgres):
    root = create_unit("live-g")
    return create_unit("live-mg", base=root, factor=Fraction(1, 1000))


@pytest.mark.parametrize(
    "human, kind, expected",
    [
        (False, "deactivated", REVOKED),
        (False, "grant_removed", ADMIN_REQUIRED),
        (False, "key_rotated", REVOKED),
        (True, "deactivated", REVOKED),
        (True, "session_revoked", REVOKED),
        (True, "grant_removed", ADMIN_REQUIRED),
    ],
    ids=[
        "service-deactivated", "service-grant_removed", "service-key_rotated",
        "human-deactivated", "human-session_revoked", "human-grant_removed",
    ],
)
def test_unit_update_is_refused_when_platform_authority_is_lost_before_commit(
    unit, api_client, human, kind, expected
):
    admin = commit_platform_admin("Platform Admin", human=human)
    client = api_client(principal=admin, overrides={require_platform_admin: admit_then_revoke(kind)})
    before = unit_state(unit)

    response = client.put(f"/api/units/{unit}", json={"conversion_factor": "1/100"})

    assert refusal(response) == expected
    assert unit_state(unit) == before


@pytest.mark.parametrize(
    "kind", ["deactivated", "session_revoked", "grant_removed"], ids=["identity", "session", "grant"]
)
def test_unit_update_authority_is_locked_until_commit(unit, api_client, monkeypatch, kind):
    admin = commit_platform_admin("Platform Admin", human=True)
    race = Race(
        revocation(kind, admin),
        lambda db: db.scalar(select(Unit.conversion_factor_denominator).where(Unit.id == unit)),
    )
    before_call(monkeypatch, units_endpoint, "log_event", race.start_and_wait_blocked)

    response = api_client(principal=admin).put(
        f"/api/units/{unit}", json={"conversion_factor": "1/100"}
    )
    race.join()

    assert response.status_code == 200, response.text
    assert race.observed == 100
    assert unit_state(unit).audit_rows == 1


def test_unit_update_expiring_session_commits_nothing(unit, api_client, monkeypatch):
    admin = commit_platform_admin("Platform Admin", human=True)
    expiring = admin.model_copy(
        update={"credential_expires_at": datetime.now(timezone.utc) + timedelta(milliseconds=300)}
    )
    before_call(monkeypatch, units_endpoint, "log_event", lambda: sleep(0.5))
    before = unit_state(unit)

    response = api_client(principal=expiring).put(
        f"/api/units/{unit}", json={"conversion_factor": "1/100"}
    )

    assert refusal(response) == REVOKED
    assert unit_state(unit) == before
