"""Granting and revoking workspace memberships, observed through the API and the database."""

from uuid import uuid4

import pytest

from app.db.database import SessionLocal
from app.models.domain import Role
from app.schemas.auth import Principal
from tests.factories.access_requests import (
    admin as admin,
)
from tests.factories.access_requests import (
    admin_client as admin_client,
)
from tests.factories.access_requests import (
    commit_workspace,
)
from tests.factories.users import (
    commit_membership,
    commit_user,
    identity_state,
    memberships,
    user_audit_rows,
    user_path,
)
from tests.factories.users import (
    two_accounts as two_accounts,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("jwt_session_mode")]


def _grant(client, user_id, workspace_id, role: str):
    return client.post(
        user_path(user_id, "/memberships"), json={"workspace_id": str(workspace_id), "role": role}
    )


def _revoke(client, user_id, workspace_id):
    return client.delete(user_path(user_id, f"/memberships/{workspace_id}"))


def test_assign_membership_grants_workspace_access(admin_client):
    user_id, workspace = commit_user(), commit_workspace("lab", "Lab")

    response = _grant(admin_client, user_id, workspace, "scientist")

    assert response.status_code == 200, response.text
    assert response.json()["memberships"] == [
        {
            "workspace_id": str(workspace),
            "workspace_slug": "lab",
            "workspace_name": "Lab",
            "role": "scientist",
            "is_active": True,
        }
    ]
    assert memberships(user_id) == {workspace: ("scientist", True)}


def test_assign_membership_shows_up_in_that_users_auth_me(api_client, admin_client):
    user_id, workspace = commit_user(), commit_workspace("lab", "Lab")
    assert _grant(admin_client, user_id, workspace, "scientist").status_code == 200
    member = Principal(
        id=user_id, display_name="Ada Lovelace", principal_type="user", roles=[], platform_roles=[]
    )

    response = api_client(principal=member).get("/api/auth/me")

    assert response.status_code == 200, response.text
    assert response.json()["workspaces"] == [
        {
            "id": str(workspace),
            "slug": "lab",
            "name": "Lab",
            "role": "scientist",
            "dataset_citation": None,
        }
    ]


def test_assign_membership_reactivates_a_revoked_row(admin_client):
    user_id, workspace = commit_user(), commit_workspace("lab", "Lab")
    commit_membership(user_id, workspace, "viewer", is_active=False)

    response = _grant(admin_client, user_id, workspace, "admin")

    assert response.status_code == 200, response.text
    assert memberships(user_id) == {workspace: ("admin", True)}


def test_a_grant_that_changes_nothing_is_not_recorded(admin_client):
    user_id, workspace = commit_user(), commit_workspace("lab", "Lab")
    commit_membership(user_id, workspace, "viewer")
    before = identity_state()

    response = _grant(admin_client, user_id, workspace, "viewer")

    assert response.status_code == 200, response.text
    assert response.json()["memberships"][0]["role"] == "viewer"
    assert identity_state() == before


def test_assign_membership_reports_an_unknown_workspace(admin_client):
    user_id = commit_user()
    before = identity_state()

    response = _grant(admin_client, user_id, uuid4(), "viewer")

    assert response.status_code == 404
    assert response.json()["detail"] == {"code": "workspace_not_found"}
    assert identity_state() == before


def test_assign_membership_reports_a_role_the_database_does_not_have(admin_client):
    user_id, workspace = commit_user(), commit_workspace("lab", "Lab")
    with SessionLocal() as db:
        db.query(Role).filter(Role.name == "viewer").delete()
        db.commit()
    before = identity_state()

    response = _grant(admin_client, user_id, workspace, "viewer")

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "unknown_role"
    assert identity_state() == before


def test_revoke_membership_deactivates_rather_than_deleting(admin_client):
    user_id, workspace = commit_user(), commit_workspace("lab", "Lab")
    commit_membership(user_id, workspace, "scientist")

    response = _revoke(admin_client, user_id, workspace)

    assert response.status_code == 200, response.text
    assert response.json()["memberships"][0]["is_active"] is False
    assert memberships(user_id) == {workspace: ("scientist", False)}


def test_revoking_an_inactive_membership_again_writes_nothing(admin_client):
    user_id, workspace = commit_user(), commit_workspace("lab", "Lab")
    commit_membership(user_id, workspace, "scientist")
    assert _revoke(admin_client, user_id, workspace).status_code == 200
    before = identity_state()

    response = _revoke(admin_client, user_id, workspace)

    assert response.status_code == 200, response.text
    assert response.json()["memberships"][0]["is_active"] is False
    assert identity_state() == before
    assert [row.after_json["event"] for row in user_audit_rows()] == ["membership_revoked"]


def test_revoke_membership_reports_a_missing_grant(admin_client):
    user_id, workspace = commit_user(), commit_workspace("lab", "Lab")

    response = _revoke(admin_client, user_id, workspace)

    assert response.status_code == 404
    assert response.json()["detail"] == {"code": "membership_not_found"}


def test_revoking_one_membership_leaves_the_other_account_alone(admin_client, two_accounts):
    """Acts on the second account: a writer taking the first matching row would revoke Alice."""
    response = _revoke(admin_client, two_accounts.bob, two_accounts.lab)

    assert response.status_code == 200, response.text
    assert memberships(two_accounts.bob) == {two_accounts.lab: ("viewer", False)}
    assert memberships(two_accounts.alice) == {two_accounts.lab: ("technician", True)}


def test_assigning_a_membership_targets_only_the_named_account(admin_client, two_accounts):
    response = _grant(admin_client, two_accounts.bob, two_accounts.annex, "admin")

    assert response.status_code == 200, response.text
    assert response.json()["id"] == str(two_accounts.bob)
    assert {m["workspace_slug"] for m in response.json()["memberships"]} == {"lab", "annex"}
    assert two_accounts.annex not in memberships(two_accounts.alice)


def test_re_roling_one_account_does_not_re_role_another(admin_client, two_accounts):
    response = _grant(admin_client, two_accounts.bob, two_accounts.lab, "admin")

    assert response.status_code == 200, response.text
    assert memberships(two_accounts.bob) == {two_accounts.lab: ("admin", True)}
    assert memberships(two_accounts.alice) == {two_accounts.lab: ("technician", True)}
