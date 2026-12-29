"""The first-administrator bootstrap command, against the migrated schema."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, select

from app.core.passwords import verify_password
from app.db.bootstrap_admin import BootstrapAdminError, BootstrapResult, bootstrap_admin
from app.db.database import SessionLocal
from app.models.domain import Role, User, UserRole, Workspace, WorkspaceMembership
from tests.factories.access_requests import commit_workspace
from tests.factories.credentials import store_hash, stored_hash
from tests.factories.users import (
    OPERATOR_EMAIL,
    OPERATOR_PASSWORD,
    commit_user,
    identity_state,
    memberships,
    signed_in,
    user_audit_rows,
)
from tests.factories.users import login_mode as login_mode

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("requires_postgres")]


def _refusing_password() -> str:
    raise AssertionError("The password provider must not be called on an existing account")


def _bootstrap(
    password_provider=lambda: OPERATOR_PASSWORD, *, email: str = OPERATOR_EMAIL, **options
) -> BootstrapResult:
    with SessionLocal() as db:
        return bootstrap_admin(db, email=email, password_provider=password_provider, **options)


def _platform_roles(user_id: UUID) -> list[str]:
    with SessionLocal() as db:
        return list(
            db.scalars(
                select(Role.name)
                .join(UserRole, UserRole.role_id == Role.id)
                .where(UserRole.user_id == user_id)
            )
        )


def _refused(match: str, password_provider=lambda: OPERATOR_PASSWORD, **options) -> None:
    before = identity_state()
    with pytest.raises(BootstrapAdminError, match=match):
        _bootstrap(password_provider, **options)
    assert identity_state() == before


@pytest.mark.core
def test_bootstrap_creates_workspace_user_role_and_membership():
    result = _bootstrap()

    assert result.created_user is True
    with SessionLocal() as db:
        user = db.get_one(User, result.user_id)
        assert (user.email, user.is_active) == (OPERATOR_EMAIL, True)
        assert verify_password(OPERATOR_PASSWORD, user.password_hash)
        workspace = db.get_one(Workspace, result.workspace_id)
        assert (workspace.slug, workspace.status) == ("default", "active")
    assert _platform_roles(result.user_id) == ["admin"]
    assert memberships(result.user_id) == {result.workspace_id: ("admin", True)}


def test_bootstrap_normalizes_the_administrator_address():
    result = _bootstrap(email="  Operator@Example.COM ")

    assert result.email == OPERATOR_EMAIL
    with SessionLocal() as db:
        assert db.get_one(User, result.user_id).email == OPERATOR_EMAIL


def test_bootstrap_rejects_a_value_that_is_not_an_address():
    _refused("Not an email address", email="not-an-address")


def test_a_second_run_writes_nothing_and_never_resets_the_password():
    _bootstrap()
    before = identity_state()

    repeat = _bootstrap(_refusing_password)

    assert (repeat.changes, repeat.created_user) == ((), False)
    assert identity_state() == before


@pytest.mark.core
def test_bootstrap_refuses_when_other_accounts_exist():
    commit_user("someone@example.com")

    _refused("already has user accounts")


def test_force_add_creates_an_administrator_alongside_existing_accounts():
    other = commit_user("someone@example.com")

    result = _bootstrap(force_add=True)

    assert result.created_user is True
    assert result.user_id != other
    assert _platform_roles(result.user_id) == ["admin"]
    assert _platform_roles(other) == []


def test_bootstrap_adopts_an_existing_workspace():
    workspace_id = commit_workspace("default", "Already Here")

    result = _bootstrap()

    assert result.workspace_id == workspace_id
    with SessionLocal() as db:
        assert db.get_one(Workspace, workspace_id).name == "Already Here"


def test_bootstrap_reactivates_a_revoked_membership():
    first = _bootstrap()
    with SessionLocal() as db:
        db.scalars(
            select(WorkspaceMembership).where(WorkspaceMembership.user_id == first.user_id)
        ).one().is_active = False
        db.commit()

    result = _bootstrap(_refusing_password)

    assert result.changes == ("workspace admin membership",)
    assert memberships(first.user_id) == {first.workspace_id: ("admin", True)}


def test_bootstrap_refuses_a_database_without_the_role_vocabulary():
    with SessionLocal() as db:
        db.execute(delete(Role).where(Role.name == "admin"))
        db.commit()

    _refused("schema baseline")


def test_bootstrap_refuses_a_password_below_the_policy_floor():
    _refused("at least", lambda: "short")


def test_bootstrapped_admin_can_sign_in_and_sees_one_workspace(login_mode):
    result = _bootstrap()

    with signed_in(OPERATOR_EMAIL, OPERATOR_PASSWORD) as client:
        principal = client.get("/api/auth/me")
        assert principal.status_code == 200, principal.text
        body = principal.json()
        assert (body["id"], body["platform_roles"]) == (str(result.user_id), ["admin"])
        assert [entry["role"] for entry in body["workspaces"]] == ["admin"]
        assert body["active_workspace"]["slug"] == result.workspace_slug

        directory = client.get("/api/users")
        assert directory.status_code == 200, directory.text
        assert "password_hash" not in directory.text


@pytest.mark.core
def test_bootstrap_refuses_to_promote_an_existing_account():
    commit_user(OPERATOR_EMAIL)

    _refused("will not promote an existing account", _refusing_password)


def test_force_add_promotes_an_existing_account_without_touching_its_password():
    user_id = commit_user(OPERATOR_EMAIL)
    their_hash = "$argon2id$v=19$m=65536,t=3,p=4$their-own-hash"
    store_hash(user_id, their_hash)

    result = _bootstrap(_refusing_password, force_add=True)

    assert (result.created_user, result.user_id) == (False, user_id)
    assert stored_hash(user_id) == their_hash
    assert _platform_roles(user_id) == ["admin"]
    assert memberships(user_id) == {result.workspace_id: ("admin", True)}


def test_a_bootstrap_whose_audit_fails_commits_nothing(rejecting_audit):
    before = identity_state()

    with SessionLocal() as db, pytest.raises(Exception, match="forced audit failure"):
        bootstrap_admin(
            db, email=f"{uuid4().hex}@example.com", password_provider=lambda: OPERATOR_PASSWORD
        )

    assert identity_state() == before
    assert user_audit_rows() == []
