"""The demo-workspace half of demo seeding, against the migrated schema."""

import pytest
from sqlalchemy import delete, func, select

from app.core.demo_access import DEMO_WORKSPACE_SLUG
from app.db.database import SessionLocal
from app.db.ensure_demo_workspace import (
    DEMO_WORKSPACE_NAME,
    DemoWorkspaceError,
    DemoWorkspaceResult,
    ensure_demo_workspace,
)
from app.models.domain import Role, Workspace
from tests.factories.access_requests import commit_workspace
from tests.factories.users import (
    OPERATOR_EMAIL,
    commit_membership,
    commit_user,
    identity_state,
    memberships,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("requires_postgres")]


def _ensure(email: str = OPERATOR_EMAIL) -> DemoWorkspaceResult:
    with SessionLocal() as db:
        return ensure_demo_workspace(db, email=email)


def _workspace_count() -> int:
    with SessionLocal() as db:
        return db.scalar(select(func.count()).select_from(Workspace)) or 0


def _refused(match: str, email: str = OPERATOR_EMAIL) -> None:
    before = (identity_state(), _workspace_count())
    with pytest.raises(DemoWorkspaceError, match=match):
        _ensure(email)
    assert (identity_state(), _workspace_count()) == before


def test_creates_the_workspace_and_the_admin_membership():
    user_id = commit_user(OPERATOR_EMAIL)

    result = _ensure()

    assert (result.user_id, result.workspace_slug) == (user_id, DEMO_WORKSPACE_SLUG)
    assert result.changes == ("workspace demo-lab", "workspace admin membership")
    with SessionLocal() as db:
        workspace = db.get_one(Workspace, result.workspace_id)
        assert (workspace.slug, workspace.name, workspace.status) == (
            DEMO_WORKSPACE_SLUG,
            DEMO_WORKSPACE_NAME,
            "active",
        )
    assert memberships(user_id) == {result.workspace_id: ("admin", True)}


def test_normalizes_the_operator_address():
    commit_user(OPERATOR_EMAIL)

    assert _ensure("  Operator@Example.COM ").email == OPERATOR_EMAIL


def test_a_second_run_writes_nothing():
    commit_user(OPERATOR_EMAIL)
    first = _ensure()
    before = (identity_state(), _workspace_count())

    repeat = _ensure()

    assert (repeat.changes, repeat.workspace_id) == ((), first.workspace_id)
    assert (identity_state(), _workspace_count()) == before


def test_repairs_a_demoted_membership():
    user_id = commit_user(OPERATOR_EMAIL)
    workspace_id = commit_workspace(DEMO_WORKSPACE_SLUG, "Demo Lab")
    commit_membership(user_id, workspace_id, "viewer", is_active=False)

    result = _ensure()

    assert result.changes == ("workspace admin membership",)
    assert memberships(user_id) == {workspace_id: ("admin", True)}


def test_refuses_an_address_with_no_account():
    _refused("bootstrap_admin")


def test_refuses_a_deactivated_account():
    commit_user(OPERATOR_EMAIL, is_active=False)

    _refused("deactivated")


def test_refuses_a_value_that_is_not_an_address():
    commit_user(OPERATOR_EMAIL)

    _refused("Not an email address", "not-an-address")


def test_refuses_an_archived_workspace_on_the_slug():
    commit_user(OPERATOR_EMAIL)
    workspace_id = commit_workspace(DEMO_WORKSPACE_SLUG, "Demo Lab")
    with SessionLocal() as db:
        db.get_one(Workspace, workspace_id).status = "archived"
        db.commit()

    _refused("archived")


def test_refuses_a_database_without_the_role_vocabulary():
    commit_user(OPERATOR_EMAIL)
    with SessionLocal() as db:
        db.execute(delete(Role).where(Role.name == "admin"))
        db.commit()

    _refused("schema baseline")
