"""A users write re-checks live platform authority and holds it until commit (#1366)."""

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.api.endpoints import users as users_endpoint
from app.core.auth import require_auth
from app.core.authorization import require_platform_admin
from app.db.database import SessionLocal
from app.db.seeds.runner import seed_development
from app.main import app
from app.models.domain import User
from app.schemas.auth import Principal
from tests.factories.access_requests import admin as admin, mail as mail
from tests.factories.platform_admins import commit_platform_admin
from tests.factories.users import (
    EACH_WRITE,
    USERS,
    WRITES,
    commit_targets,
    identity_state,
    new_account,
    user_path,
)
from tests.platform_route_support import (
    ADMIN_REQUIRED,
    REVOKED,
    Race,
    admit_then_revoke,
    before_call,
    expiring_in_command,
    refusal,
    revocation,
)

pytestmark = [pytest.mark.integration, pytest.mark.core, pytest.mark.usefixtures("jwt_session_mode")]


def _refused_after_losing(api_client, actor: Principal, write: str, kind: str):
    targets = commit_targets()
    baseline = []
    revoke = admit_then_revoke(kind)

    def dependency(principal: Principal = Depends(require_auth)) -> Principal:
        revoke(principal)
        baseline.append(identity_state())
        return principal

    client = api_client(principal=actor, overrides={require_platform_admin: dependency})
    response = WRITES[write](client, targets)
    return refusal(response), baseline == [identity_state()]


@EACH_WRITE
@pytest.mark.parametrize(
    "kind, expected",
    [("deactivated", REVOKED), ("session_revoked", REVOKED), ("grant_removed", ADMIN_REQUIRED)],
    ids=["deactivated", "session_revoked", "grant_removed"],
)
def test_user_admin_write_is_refused_when_platform_authority_is_removed_before_commit(
    api_client, admin, mail, write, kind, expected
):
    assert _refused_after_losing(api_client, admin, write, kind) == (expected, True)
    mail.assert_not_called()


@EACH_WRITE
@pytest.mark.parametrize("kind, expected", [("key_rotated", REVOKED), ("grant_removed", ADMIN_REQUIRED)])
def test_service_principal_admin_write_is_refused_when_its_key_or_grant_changes(
    requires_postgres, api_client, mail, write, kind, expected
):
    service = commit_platform_admin("Platform Service")

    assert _refused_after_losing(api_client, service, write, kind) == (expected, True)
    mail.assert_not_called()


@EACH_WRITE
def test_a_service_principal_with_the_admin_grant_can_write(requires_postgres, api_client, mail, write):
    response = WRITES[write](api_client(principal=commit_platform_admin("Platform Service")), commit_targets())

    assert response.status_code in (200, 201), response.text


@pytest.mark.parametrize(
    "kind", ["deactivated", "session_revoked", "grant_removed"], ids=["identity", "session", "grant"]
)
def test_user_admin_write_holds_platform_authority_until_commit(
    api_client, admin, monkeypatch, kind
):
    targets = commit_targets()
    race = Race(
        revocation(kind, admin),
        lambda db: db.scalar(select(User.display_name).where(User.id == targets.user)),
    )
    before_call(monkeypatch, users_endpoint, "record_user_updated", race.start_and_wait_blocked)

    response = WRITES["update"](api_client(principal=admin), targets)
    race.join()

    assert response.status_code == 200, response.text
    assert race.observed == "Renamed"


def test_session_expiry_after_staging_commits_nothing(api_client, admin, monkeypatch):
    expiring = expiring_in_command(monkeypatch, users_endpoint, admin, name="record_user_updated")
    targets = commit_targets()
    before = identity_state()

    response = WRITES["update"](api_client(principal=expiring), targets)

    assert refusal(response) == REVOKED
    assert identity_state() == before


def test_development_persona_can_write_with_auth_disabled(requires_postgres, monkeypatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    with SessionLocal() as db:
        seed_development(db)
        db.commit()

    with TestClient(app) as client:
        created = client.post(
            USERS, json=new_account(), headers={"X-Dev-Persona": "workspace-administrator"}
        )
        renamed = client.patch(
            user_path(created.json()["id"]),
            json={"display_name": "Renamed"},
            headers={"X-Dev-Persona": "workspace-administrator"},
        )

    assert created.status_code == 201, created.text
    assert renamed.status_code == 200, renamed.text
