"""Revision archived_ws_member_20261108_01 keeps stored memberships and guards new ones."""

import pytest
from sqlalchemy import text

from tests.factories.access_requests import commit_workspace
from tests.factories.users import commit_membership, commit_user, memberships
from tests.migration_fixtures import _alembic
from tests.migration_fixtures import migrated_engine as migrated_engine
from tests.test_membership_workspace_status import REACTIVATE, refusal, set_status

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "guard_allowlists_20261108_01"


def test_upgrade_keeps_an_active_membership_written_without_the_guard(
    guarded_database, migrated_engine
):
    user_id, workspace = commit_user(), commit_workspace("lab", "Lab")
    commit_membership(user_id, workspace, "viewer", is_active=False)
    set_status(workspace, "archived")

    downgraded = _alembic(guarded_database, "downgrade", PREVIOUS_REVISION)
    assert downgraded.returncode == 0, downgraded.stderr
    with migrated_engine.begin() as connection:
        connection.execute(text(REACTIVATE), {"workspace": workspace})

    upgraded = _alembic(guarded_database, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr
    assert memberships(user_id) == {workspace: ("viewer", True)}
    assert refusal(migrated_engine, REACTIVATE, {"workspace": workspace}) == (
        "23514",
        f"workspace {workspace} is not active",
    )
    checked = _alembic(guarded_database, "check")
    assert checked.returncode == 0, checked.stdout + checked.stderr
