"""Tests for the demo-workspace half of demo seeding."""

from uuid import uuid4

import pytest

from app.db.ensure_demo_workspace import (
    DEMO_WORKSPACE_NAME,
    DEMO_WORKSPACE_SLUG,
    DemoWorkspaceError,
    ensure_demo_workspace,
)
from app.models.domain import User, Workspace, WorkspaceMembership
from tests.identity_doubles import ADMIN_ROLE_ID, FakeIdentityDB

OPERATOR_EMAIL = "operator@example.com"


def _operator(email=OPERATOR_EMAIL, is_active=True):
    return User(
        id=uuid4(),
        email=email,
        display_name="Platform Administrator",
        is_active=is_active,
    )


def test_creates_the_workspace_and_the_admin_membership():
    """Should build both rows the demo needs from an account that already exists."""
    user = _operator()
    db = FakeIdentityDB(users=[user])

    result = ensure_demo_workspace(db, email=OPERATOR_EMAIL)

    workspace = db.tables[Workspace][0]
    assert workspace.slug == DEMO_WORKSPACE_SLUG
    assert workspace.name == DEMO_WORKSPACE_NAME
    assert workspace.status == "active"

    membership = db.tables[WorkspaceMembership][0]
    assert membership.workspace_id == workspace.id
    assert membership.user_id == user.id
    assert membership.role_id == ADMIN_ROLE_ID
    assert membership.is_active is True

    assert result.workspace_id == workspace.id
    assert result.user_id == user.id
    assert result.changes == ("workspace demo-lab", "workspace admin membership")
    assert db.committed == 1


def test_normalizes_the_operator_address():
    """Should find the account under the form sign-in stores it in."""
    db = FakeIdentityDB(users=[_operator()])

    result = ensure_demo_workspace(db, email="  Operator@Example.COM ")

    assert result.email == OPERATOR_EMAIL


def test_a_second_run_writes_nothing():
    """Should adopt the existing workspace and membership rather than duplicating them."""
    db = FakeIdentityDB(users=[_operator()])
    first = ensure_demo_workspace(db, email=OPERATOR_EMAIL)

    repeat = ensure_demo_workspace(db, email=OPERATOR_EMAIL)

    assert repeat.changes == ()
    assert repeat.workspace_id == first.workspace_id
    assert len(db.tables[Workspace]) == 1
    assert len(db.tables[WorkspaceMembership]) == 1


def test_repairs_a_demoted_membership():
    """Should restore admin on a membership an earlier run left inactive."""
    user = _operator()
    workspace = Workspace(id=uuid4(), slug=DEMO_WORKSPACE_SLUG, name="Demo Lab", status="active")
    membership = WorkspaceMembership(
        id=uuid4(),
        workspace_id=workspace.id,
        user_id=user.id,
        role_id=uuid4(),
        is_active=False,
    )
    db = FakeIdentityDB(users=[user], workspaces=[workspace], memberships=[membership])

    result = ensure_demo_workspace(db, email=OPERATOR_EMAIL)

    assert result.changes == ("workspace admin membership",)
    assert membership.is_active is True
    assert membership.role_id == ADMIN_ROLE_ID
    assert len(db.tables[WorkspaceMembership]) == 1


def test_refuses_an_address_with_no_account():
    """Should send the operator to bootstrap_admin instead of seeding a workspace nobody can reach."""
    db = FakeIdentityDB()

    with pytest.raises(DemoWorkspaceError, match="bootstrap_admin"):
        ensure_demo_workspace(db, email=OPERATOR_EMAIL)

    assert db.tables[Workspace] == []
    assert db.committed == 0


def test_refuses_a_deactivated_account():
    """Should not hand a demo workspace to an account that cannot sign in."""
    db = FakeIdentityDB(users=[_operator(is_active=False)])

    with pytest.raises(DemoWorkspaceError, match="deactivated"):
        ensure_demo_workspace(db, email=OPERATOR_EMAIL)

    assert db.tables[Workspace] == []


def test_refuses_a_value_that_is_not_an_address():
    """Should refuse before writing anything, as an operator-facing error."""
    db = FakeIdentityDB(users=[_operator()])

    with pytest.raises(DemoWorkspaceError, match="Not an email address"):
        ensure_demo_workspace(db, email="not-an-address")

    assert db.committed == 0


def test_refuses_an_archived_workspace_on_the_slug():
    """Should not quietly reactivate a workspace somebody archived."""
    workspace = Workspace(
        id=uuid4(),
        slug=DEMO_WORKSPACE_SLUG,
        name="Demo Lab",
        status="archived",
    )
    db = FakeIdentityDB(users=[_operator()], workspaces=[workspace])

    with pytest.raises(DemoWorkspaceError, match="archived"):
        ensure_demo_workspace(db, email=OPERATOR_EMAIL)

    assert db.tables[WorkspaceMembership] == []
    assert db.committed == 0


def test_refuses_an_unmigrated_database():
    """Should say the schema baseline is missing rather than create a role."""
    db = FakeIdentityDB(users=[_operator()], roles=[])

    with pytest.raises(DemoWorkspaceError, match="schema baseline"):
        ensure_demo_workspace(db, email=OPERATOR_EMAIL)
