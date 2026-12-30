"""Granting and revoking workspace memberships, observed through the API and the database."""

import pytest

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


def test_repeating_a_grant_or_a_revoke_is_not_recorded(admin_client):
    user_id, workspace = commit_user(), commit_workspace("lab", "Lab")
    commit_membership(user_id, workspace, "viewer")
    before = identity_state()

    granted = _grant(admin_client, user_id, workspace, "viewer")

    assert granted.status_code == 200, granted.text
    assert granted.json()["memberships"][0]["role"] == "viewer"
    assert identity_state() == before

    assert _revoke(admin_client, user_id, workspace).status_code == 200
    before = identity_state()
    repeated = _revoke(admin_client, user_id, workspace)
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["memberships"][0]["is_active"] is False
    assert identity_state() == before
    assert [row.after_json["event"] for row in user_audit_rows()] == ["membership_revoked"]


def test_changing_one_accounts_memberships_leaves_the_other_alone(admin_client, two_accounts):
    """Acts on the second account: a writer taking the first matching row would change Alice."""
    bob, lab, annex = two_accounts.bob, two_accounts.lab, two_accounts.annex

    assert _grant(admin_client, bob, lab, "admin").status_code == 200
    granted = _grant(admin_client, bob, annex, "viewer")
    assert granted.json()["id"] == str(bob)
    assert memberships(bob) == {lab: ("admin", True), annex: ("viewer", True)}
    assert _revoke(admin_client, bob, lab).status_code == 200

    assert memberships(bob) == {lab: ("admin", False), annex: ("viewer", True)}
    assert memberships(two_accounts.alice) == {lab: ("technician", True)}
