"""Creating and changing accounts, observed through the API and the committed database."""

import pytest
from sqlalchemy import select

from app.core.passwords import verify_password
from app.db.database import SessionLocal
from app.models.domain import Role, User, UserRole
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
    commit_session,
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

ROTATED = "a-brand-new-password"


def _user(user_id) -> User:
    with SessionLocal() as db:
        return db.get(User, user_id)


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


def test_create_user_stores_a_verifiable_hash(admin_client):
    response = admin_client.post(USERS, json=new_account(email="  New.Person@Example.COM "))

    assert response.status_code == 201, response.text
    assert response.json()["email"] == "new.person@example.com"
    assert response.json()["platform_roles"] == ["scientist"]
    created = _user(response.json()["id"])
    assert created.password_hash != MEMBER_PASSWORD
    assert verify_password(MEMBER_PASSWORD, created.password_hash)


def test_a_created_user_can_immediately_sign_in(api_client, admin_client):
    created = admin_client.post(USERS, json=new_account(email="new.person@example.com"))
    assert created.status_code == 201, created.text

    signed_in = api_client().post(
        "/api/auth/login", json={"email": "New.Person@example.com", "password": MEMBER_PASSWORD}
    )

    assert signed_in.status_code == 200, signed_in.text
    assert signed_in.json()["id"] == created.json()["id"]
    assert signed_in.json()["platform_roles"] == ["scientist"]


def test_create_user_rejects_a_duplicate_email(admin_client):
    commit_user("taken@example.com")
    before = identity_state()

    response = admin_client.post(USERS, json=new_account(email="TAKEN@example.com"))

    assert response.status_code == 409
    assert response.json()["detail"] == {"code": "email_already_exists"}
    assert identity_state() == before


def test_create_user_reports_a_role_the_database_does_not_have(admin_client):
    with SessionLocal() as db:
        db.query(Role).filter(Role.name == "scientist").delete()
        db.commit()
    before = identity_state()

    response = admin_client.post(USERS, json=new_account())

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "unknown_role"
    assert identity_state() == before


def test_patch_sets_a_new_password(admin_client):
    user_id = commit_user()

    response = admin_client.patch(user_path(user_id), json={"password": ROTATED})

    assert response.status_code == 200, response.text
    assert verify_password(ROTATED, _user(user_id).password_hash)


def test_patch_deactivates_without_touching_other_fields(admin_client):
    user_id = commit_user()

    response = admin_client.patch(user_path(user_id), json={"is_active": False})

    assert response.status_code == 200, response.text
    assert response.json()["is_active"] is False
    user = _user(user_id)
    assert (user.is_active, user.display_name, user.password_hash) == (False, "Ada Lovelace", None)


@pytest.mark.parametrize(
    "body",
    [
        pytest.param({}, id="empty-update"),
        pytest.param({"password": None}, id="explicit-null"),
        pytest.param(
            {"display_name": "Renamed", "platform_roles": ["admin"]},
            id="field-the-endpoint-does-not-implement",
        ),
    ],
)
def test_patch_rejects_an_update_it_cannot_apply(admin_client, body):
    user_id = commit_user()
    before = identity_state()

    response = admin_client.patch(user_path(user_id), json=body)

    assert response.status_code == 422
    assert identity_state() == before


def test_patch_reports_an_unknown_user(admin_client):
    before = identity_state()

    response = admin_client.patch(
        user_path("00000000-0000-0000-0000-000000000000"), json={"is_active": False}
    )

    assert response.status_code == 404
    assert response.json()["detail"] == {"code": "user_not_found"}
    assert identity_state() == before


def test_patching_one_account_leaves_the_other_alone(admin_client, two_accounts):
    response = admin_client.patch(user_path(two_accounts.bob), json={"password": ROTATED})

    assert response.status_code == 200, response.text
    assert response.json()["id"] == str(two_accounts.bob)
    assert verify_password(ROTATED, _user(two_accounts.bob).password_hash)
    assert _user(two_accounts.alice).password_hash is None


def test_deactivating_an_account_is_recorded(admin_client, caplog):
    user_id = commit_user()

    with caplog.at_level("INFO"):
        response = admin_client.patch(user_path(user_id), json={"is_active": False})

    assert response.status_code == 200, response.text
    assert f"Updated user {user_id}" in caplog.text
    assert "is_active=False" in caplog.text
    [row] = user_audit_rows()
    assert (row.action, row.target_type, row.target_id) == ("update", "user", str(user_id))
    assert row.actor == "Platform Admin"
    assert row.before_json["is_active"] is True
    assert row.after_json["is_active"] is False
    assert "password_hash" not in row.after_json
    assert row.workspace_id is None


def test_a_patch_that_changes_nothing_is_not_recorded(admin_client):
    user_id = commit_user()

    response = admin_client.patch(user_path(user_id), json={"display_name": "Ada Lovelace"})

    assert response.status_code == 200, response.text
    assert user_audit_rows() == []


def test_setting_a_password_revokes_every_live_session(admin_client):
    user_id, other_id = commit_user(), commit_user("other@example.com")
    mine, mine_too = commit_session(user_id), commit_session(user_id)
    already = commit_session(user_id, revoked_reason="logout")
    theirs = commit_session(other_id)

    response = admin_client.patch(user_path(user_id), json={"password": MEMBER_PASSWORD})

    assert response.status_code == 200, response.text
    assert session_reasons(user_id) == {
        mine: "password_changed",
        mine_too: "password_changed",
        already: "logout",
    }
    assert session_reasons(other_id) == {theirs: None}


def test_deactivating_an_account_revokes_its_sessions(admin_client):
    user_id = commit_user()
    session = commit_session(user_id)

    response = admin_client.patch(user_path(user_id), json={"is_active": False})

    assert response.status_code == 200, response.text
    assert session_reasons(user_id) == {session: "deactivated"}


def test_renaming_an_account_leaves_its_sessions_alone(admin_client):
    user_id = commit_user()
    session = commit_session(user_id)

    response = admin_client.patch(user_path(user_id), json={"display_name": "Renamed"})

    assert response.status_code == 200, response.text
    assert session_reasons(user_id) == {session: None}


def _actor_with_a_password(api_client, other_admin: str):
    with SessionLocal() as db:
        actor = create_platform_admin(db, "last-admin")
        admin_role = db.scalars(select(Role.id).where(Role.name == "admin")).one()
        db.commit()
    set_password(actor.id, "existing-administrator-password")
    other = commit_user(
        "other-admin@example.com",
        password=None if other_admin == "passwordless" else "other-admin-password",
        is_active=other_admin != "inactive",
    )
    if other_admin == "workspace_only":
        commit_membership(other, commit_workspace("lab", "Lab"), "admin")
    elif other_admin != "absent":
        with SessionLocal() as db:
            db.add(UserRole(user_id=other, role_id=admin_role))
            db.commit()
    return actor, api_client(principal=actor)


@pytest.mark.parametrize(
    "other_admin", ["absent", "passwordless", "inactive", "workspace_only", "ready"]
)
def test_deactivation_preserves_an_administrator_who_can_sign_in(
    requires_postgres, api_client, other_admin
):
    actor, client = _actor_with_a_password(api_client, other_admin)
    before = identity_state()

    response = client.patch(
        user_path(actor.id),
        json={"is_active": False, "display_name": "Changed", "password": MEMBER_PASSWORD},
    )

    if other_admin == "ready":
        assert response.status_code == 200, response.text
        assert _user(actor.id).is_active is False
        assert set(session_reasons(actor.id).values()) == {"password_changed"}
    else:
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "last_platform_admin"
        assert "with a password" in response.json()["detail"]["message"]
        assert identity_state() == before
