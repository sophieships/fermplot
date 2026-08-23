"""Tests for the first-administrator bootstrap command."""

from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.passwords import verify_password
from app.db.bootstrap_admin import (
    ADMIN_ROLE_NAME,
    BootstrapAdminError,
    bootstrap_admin,
)
from app.main import app
from app.models.domain import (
    Role,
    User,
    UserRole,
    Workspace,
    WorkspaceMembership,
)

ADMIN_EMAIL = "operator@example.com"
ADMIN_PASSWORD = "first-administrator-password"
ADMIN_ROLE_ID = UUID("6da0341e-a3d1-4327-9f4d-2469943bfb29")


class FakeQuery:
    """Chainable query double over one in-memory table."""

    def __init__(self, rows):
        self._rows = list(rows)

    def filter(self, *criteria):
        rows = self._rows
        for criterion in criteria:
            key = getattr(getattr(criterion, "left", None), "key", None)
            value = getattr(getattr(criterion, "right", None), "value", None)
            if key is None or value is None:
                continue
            rows = [row for row in rows if getattr(row, key, None) == value]
        return FakeQuery(rows)

    def all(self):
        return list(self._rows)

    def first(self):
        return self._rows[0] if self._rows else None


class FakeBootstrapDB:
    """In-memory stand-in for the identity tables the bootstrap writes."""

    def __init__(self, users=None, workspaces=None, roles=None, user_roles=None, memberships=None):
        default_roles = [Role(id=ADMIN_ROLE_ID, name=ADMIN_ROLE_NAME)]
        self.tables = {
            User: list(users or []),
            Workspace: list(workspaces or []),
            Role: default_roles if roles is None else list(roles),
            UserRole: list(user_roles or []),
            WorkspaceMembership: list(memberships or []),
        }
        self._pending = []
        self.committed = 0
        self.rolled_back = 0

    def query(self, entity):
        return FakeQuery(self.tables[entity])

    def add(self, obj):
        self._pending.append(obj)

    def flush(self):
        for obj in self._pending:
            if hasattr(type(obj), "id") and getattr(obj, "id", None) is None:
                obj.id = uuid4()
            self.tables[type(obj)].append(obj)
        self._pending = []

    def commit(self):
        self.flush()
        self.committed += 1

    def rollback(self):
        self._pending = []
        self.rolled_back += 1


def _password():
    return ADMIN_PASSWORD


def _refusing_password():
    raise AssertionError("The password provider must not be called on an existing account")


def test_bootstrap_creates_workspace_user_role_and_membership():
    """Should build the whole first-administrator chain on an empty database."""
    db = FakeBootstrapDB()

    result = bootstrap_admin(db, email=ADMIN_EMAIL, password_provider=_password)

    assert result.created_user is True
    user = db.tables[User][0]
    assert user.email == ADMIN_EMAIL
    assert verify_password(ADMIN_PASSWORD, user.password_hash)
    assert user.is_active is True

    workspace = db.tables[Workspace][0]
    assert workspace.slug == "default"
    assert workspace.status == "active"

    assert [grant.role_id for grant in db.tables[UserRole]] == [ADMIN_ROLE_ID]
    membership = db.tables[WorkspaceMembership][0]
    assert membership.user_id == user.id
    assert membership.workspace_id == workspace.id
    assert membership.role_id == ADMIN_ROLE_ID
    assert membership.is_active is True
    assert db.committed == 1


def test_bootstrap_normalizes_the_administrator_address():
    """Should store the address in the form sign-in looks it up by."""
    db = FakeBootstrapDB()

    result = bootstrap_admin(db, email="  Operator@Example.COM ", password_provider=_password)

    assert result.email == ADMIN_EMAIL
    assert db.tables[User][0].email == ADMIN_EMAIL


def test_bootstrap_rejects_a_value_that_is_not_an_address():
    """Should refuse before writing anything, as an operator-facing error."""
    db = FakeBootstrapDB()

    with pytest.raises(BootstrapAdminError, match="Not an email address"):
        bootstrap_admin(db, email="not-an-address", password_provider=_password)

    assert db.tables[User] == []
    assert db.committed == 0


def test_a_second_run_is_a_no_op():
    """Should find everything already in place and write nothing."""
    db = FakeBootstrapDB()
    bootstrap_admin(db, email=ADMIN_EMAIL, password_provider=_password)

    repeat = bootstrap_admin(db, email=ADMIN_EMAIL, password_provider=_refusing_password)

    assert repeat.changes == ()
    assert repeat.created_user is False
    assert len(db.tables[User]) == 1
    assert len(db.tables[Workspace]) == 1
    assert len(db.tables[UserRole]) == 1
    assert len(db.tables[WorkspaceMembership]) == 1


def test_a_second_run_never_resets_the_password():
    """Should leave a live administrator's credentials alone."""
    db = FakeBootstrapDB()
    bootstrap_admin(db, email=ADMIN_EMAIL, password_provider=_password)
    original_hash = db.tables[User][0].password_hash

    bootstrap_admin(db, email=ADMIN_EMAIL, password_provider=_refusing_password)

    assert db.tables[User][0].password_hash == original_hash


def test_bootstrap_refuses_when_other_accounts_exist():
    """Should refuse rather than silently add an administrator to a live system."""
    db = FakeBootstrapDB(
        users=[User(id=uuid4(), email="someone@example.com", display_name="Someone")]
    )

    with pytest.raises(BootstrapAdminError, match="already has user accounts"):
        bootstrap_admin(db, email=ADMIN_EMAIL, password_provider=_password)

    assert len(db.tables[User]) == 1
    assert db.committed == 0


def test_force_add_creates_an_administrator_alongside_existing_accounts():
    """Should add one when the operator says so explicitly."""
    db = FakeBootstrapDB(
        users=[User(id=uuid4(), email="someone@example.com", display_name="Someone")]
    )

    result = bootstrap_admin(
        db,
        email=ADMIN_EMAIL,
        password_provider=_password,
        force_add=True,
    )

    assert result.created_user is True
    assert len(db.tables[User]) == 2


def test_bootstrap_adopts_an_existing_workspace():
    """Should reuse a workspace with that slug rather than making a second one."""
    workspace = Workspace(id=uuid4(), slug="default", name="Already Here", status="active")
    db = FakeBootstrapDB(workspaces=[workspace])

    result = bootstrap_admin(db, email=ADMIN_EMAIL, password_provider=_password)

    assert len(db.tables[Workspace]) == 1
    assert db.tables[Workspace][0].name == "Already Here"
    assert result.workspace_id == workspace.id


def test_bootstrap_reactivates_a_revoked_membership():
    """Should restore access rather than leaving the administrator locked out."""
    db = FakeBootstrapDB()
    bootstrap_admin(db, email=ADMIN_EMAIL, password_provider=_password)
    membership = db.tables[WorkspaceMembership][0]
    membership.is_active = False

    result = bootstrap_admin(db, email=ADMIN_EMAIL, password_provider=_refusing_password)

    assert membership.is_active is True
    assert "workspace admin membership" in result.changes


def test_bootstrap_refuses_an_unmigrated_database():
    """Should say the schema is missing, not invent a role vocabulary."""
    db = FakeBootstrapDB(roles=[])

    with pytest.raises(BootstrapAdminError, match="schema baseline"):
        bootstrap_admin(db, email=ADMIN_EMAIL, password_provider=_password)


def test_bootstrap_refuses_a_password_below_the_policy_floor():
    """Should refuse a weak first password instead of storing its hash."""
    db = FakeBootstrapDB()

    with pytest.raises(BootstrapAdminError, match="at least"):
        bootstrap_admin(db, email=ADMIN_EMAIL, password_provider=lambda: "short")

    assert db.tables[User] == []


@pytest.mark.integration
def test_bootstrapped_admin_can_sign_in_and_sees_one_workspace(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    """Should leave a real database in a state the sign-in path fully accepts."""
    monkeypatch.setenv("AUTH_MODE", "jwt")
    # development, not production: the TestClient speaks plain HTTP, and a
    # Secure cookie would never be sent back. AUTH_MODE stays jwt, so this is
    # the real session path and not the dev-persona one, which needs
    # AUTH_MODE=disabled.
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("JWT_SECRET", "bootstrap-integration-secret-of-length")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    engine = create_engine(guarded_database.migration_database_url)
    try:
        with Session(engine) as db:
            result = bootstrap_admin(db, email=ADMIN_EMAIL, password_provider=_password)
            repeat = bootstrap_admin(db, email=ADMIN_EMAIL, password_provider=_refusing_password)
        assert result.created_user is True
        assert repeat.changes == ()
    finally:
        engine.dispose()

    with TestClient(app) as client:
        signed_in = client.post(
            "/api/auth/login",
            json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD},
        )
        assert signed_in.status_code == 200, signed_in.text
        assert signed_in.json()["platform_roles"] == ["admin"]
        assert [entry["role"] for entry in signed_in.json()["workspaces"]] == ["admin"]

        principal = client.get("/api/auth/me")
        assert principal.status_code == 200, principal.text
        assert principal.json()["id"] == str(result.user_id)
        assert principal.json()["active_workspace"]["slug"] == result.workspace_slug

        directory = client.get("/api/users")
        assert directory.status_code == 200, directory.text
        assert "password_hash" not in directory.text


def test_bootstrap_refuses_to_promote_an_existing_account():
    """Should refuse to grant admin to an address that already has an account.

    The refusal used to be nested inside the create branch, so a supplied
    address that collided with an ordinary user skipped it entirely and that
    person was silently granted platform admin on a live database.
    """
    ordinary = User(id=uuid4(), email=ADMIN_EMAIL, display_name="Ordinary Person")
    db = FakeBootstrapDB(users=[ordinary])

    with pytest.raises(BootstrapAdminError, match="will not promote an existing account"):
        bootstrap_admin(db, email=ADMIN_EMAIL, password_provider=_refusing_password)

    assert db.tables[UserRole] == []
    assert db.tables[WorkspaceMembership] == []
    assert db.committed == 0


def test_force_add_promotes_an_existing_account_without_touching_its_password():
    """Should promote only when the operator says so, and never reset the password."""
    ordinary = User(
        id=uuid4(),
        email=ADMIN_EMAIL,
        display_name="Ordinary Person",
        password_hash="$argon2id$v=19$m=65536,t=3,p=4$their-own-hash",
    )
    db = FakeBootstrapDB(users=[ordinary])

    result = bootstrap_admin(
        db,
        email=ADMIN_EMAIL,
        password_provider=_refusing_password,
        force_add=True,
    )

    assert result.created_user is False
    assert ordinary.password_hash == "$argon2id$v=19$m=65536,t=3,p=4$their-own-hash"
    assert [grant.role_id for grant in db.tables[UserRole]] == [ADMIN_ROLE_ID]
    assert db.tables[WorkspaceMembership][0].is_active is True
