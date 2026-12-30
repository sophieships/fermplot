"""Creating and changing accounts, observed through the API and the committed database."""

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import Role, UserRole
from tests.factories.access_requests import (
    admin as admin,
)
from tests.factories.access_requests import (
    admin_client as admin_client,
)
from tests.factories.access_requests import (
    commit_workspace,
)
from tests.factories.platform_admins import create_platform_admin
from tests.factories.users import (
    MEMBER_PASSWORD,
    USERS,
    commit_membership,
    commit_targets,
    commit_user,
    identity_state,
    new_account,
    session_reasons,
    set_password,
    user_audit_rows,
    user_path,
)
from tests.factories.users import (
    two_accounts as two_accounts,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("jwt_session_mode")]


def test_no_user_response_ever_carries_the_password_hash(admin_client):
    targets = commit_targets()
    responses = [
        admin_client.get(USERS),
        admin_client.post(USERS, json=new_account()),
        admin_client.patch(user_path(targets.user), json={"display_name": "Renamed"}),
        admin_client.post(
            user_path(targets.user, "/memberships"),
            json={"workspace_id": str(targets.open), "role": "viewer"},
        ),
        admin_client.delete(user_path(targets.user, f"/memberships/{targets.member_of}")),
    ]

    for response in responses:
        assert response.status_code in (200, 201), response.text
        assert "password_hash" not in response.text
        assert "argon2" not in response.text


def test_a_created_user_can_immediately_sign_in(api_client, admin_client):
    created = admin_client.post(USERS, json=new_account(email="  New.Person@Example.COM "))
    assert created.status_code == 201, created.text
    assert created.json()["email"] == "new.person@example.com"

    signed_in = api_client().post(
        "/api/auth/login", json={"email": "New.Person@example.com", "password": MEMBER_PASSWORD}
    )

    assert signed_in.status_code == 200, signed_in.text
    assert signed_in.json()["id"] == created.json()["id"]
    assert signed_in.json()["platform_roles"] == ["scientist"]


def test_a_patch_that_changes_nothing_is_not_recorded(admin_client):
    user_id = commit_user()

    response = admin_client.patch(user_path(user_id), json={"display_name": "Ada Lovelace"})

    assert response.status_code == 200, response.text
    assert user_audit_rows() == []


def test_deactivation_preserves_an_administrator_who_can_sign_in(requires_postgres, api_client):
    with SessionLocal() as db:
        actor = create_platform_admin(db, "last-admin")
        admin_role = db.scalars(select(Role.id).where(Role.name == "admin")).one()
        db.commit()
    set_password(actor.id, "existing-administrator-password")
    client = api_client(principal=actor)

    def platform_admin(email: str, **options) -> None:
        user_id = commit_user(email, **options)
        with SessionLocal() as db:
            db.add(UserRole(user_id=user_id, role_id=admin_role))
            db.commit()

    def deactivate():
        return client.patch(
            user_path(actor.id),
            json={"is_active": False, "display_name": "Changed", "password": MEMBER_PASSWORD},
        )

    assert deactivate().status_code == 409

    platform_admin("passwordless@example.com", password=None)
    platform_admin("inactive@example.com", password="other-admin-password", is_active=False)
    workspace_admin = commit_user("workspace-admin@example.com", password="other-admin-password")
    commit_membership(workspace_admin, commit_workspace("lab", "Lab"), "admin")
    before = identity_state()

    refused = deactivate()

    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "last_platform_admin"
    assert "with a password" in refused.json()["detail"]["message"]
    assert identity_state() == before

    platform_admin("ready@example.com", password="other-admin-password")
    allowed = deactivate()

    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["is_active"] is False
    assert set(session_reasons(actor.id).values()) == {"password_changed"}
