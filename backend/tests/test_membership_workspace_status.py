"""A workspace that is not active takes no new, re-roled or reactivated membership."""

from uuid import uuid4

import pytest
from sqlalchemy import text

from app.db.database import SessionLocal, engine
from tests.factories.access_requests import (
    APPROVE,
    commit_access_request,
    commit_workspace,
)
from tests.factories.access_requests import (
    admin as admin,
)
from tests.factories.access_requests import (
    admin_client as admin_client,
)
from tests.factories.access_requests import (
    mail as mail,
)
from tests.factories.users import commit_membership, commit_user, memberships, user_audit_rows
from tests.test_set_based_inputs_migration import _refusal as refusal
from tests.test_users_memberships import _grant

pytestmark = [
    pytest.mark.core,
    pytest.mark.integration,
    pytest.mark.usefixtures("jwt_session_mode"),
]

REACTIVATE = "UPDATE workspace_memberships SET is_active = true WHERE workspace_id = :workspace"
INSERT = (
    "INSERT INTO workspace_memberships (id, workspace_id, user_id, role_id, is_active)"
    " SELECT :id, :workspace, :user, id, true FROM roles WHERE name = 'viewer'"
)


def set_status(workspace_id, status: str) -> None:
    """Move one workspace to ``status`` the way corpus replacement archives it."""
    with SessionLocal() as db:
        db.execute(
            text("UPDATE workspaces SET status = :status WHERE id = :id"),
            {"status": status, "id": workspace_id},
        )
        db.commit()


@pytest.mark.parametrize("status", ["archived", "quarantined"])
def test_the_admin_api_refuses_a_grant_or_reactivation_in_an_inactive_workspace(
    admin_client, status
):
    user_id, workspace = commit_user(), commit_workspace("lab", "Lab")
    revoked = commit_workspace("old-lab", "Old lab")
    commit_membership(user_id, revoked, "viewer", is_active=False)
    set_status(workspace, status)
    set_status(revoked, status)
    audit_before = len(user_audit_rows())

    for target in (workspace, revoked):
        response = _grant(admin_client, user_id, target, "admin")
        assert response.status_code == 404, response.text
        assert response.json()["detail"] == {"code": "workspace_not_found"}

    assert memberships(user_id) == {revoked: ("viewer", False)}
    assert len(user_audit_rows()) == audit_before


def test_the_database_refuses_an_active_membership_in_an_archived_workspace():
    user_id, workspace = commit_user(), commit_workspace("lab", "Lab")
    commit_membership(user_id, workspace, "viewer", is_active=False)
    other = commit_user("grace@example.com")
    set_status(workspace, "archived")
    archived = ("23514", f"workspace {workspace} is not active")

    assert refusal(engine, REACTIVATE, {"workspace": workspace}) == archived
    assert (
        refusal(engine, INSERT, {"id": uuid4(), "workspace": workspace, "user": other}) == archived
    )
    assert memberships(user_id) == {workspace: ("viewer", False)}
    assert memberships(other) == {}


def test_an_archived_workspace_still_lets_its_memberships_be_deactivated():
    user_id, workspace = commit_user(), commit_workspace("lab", "Lab")
    commit_membership(user_id, workspace, "viewer")
    set_status(workspace, "archived")

    with engine.begin() as connection:
        connection.execute(
            text("UPDATE workspace_memberships SET is_active = false WHERE workspace_id = :id"),
            {"id": workspace},
        )

    assert memberships(user_id) == {workspace: ("viewer", False)}


def test_approval_skips_an_archived_example_workspace(admin_client, mail, monkeypatch):
    monkeypatch.setenv("DEMO_WORKSPACE_SLUG", "alpha-studies")
    set_status(commit_workspace("alpha-studies", "Alpha studies"), "archived")

    approved = admin_client.post(APPROVE.format(commit_access_request()), json={})

    assert approved.status_code == 200, approved.text
    assert [m["workspace_slug"] for m in approved.json()["user"]["memberships"]] == [
        "analytical-engines"
    ]
