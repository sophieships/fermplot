"""Tests for the platform-admin user management API, with workspace enforcement forced on."""

from contextlib import nullcontext
from datetime import UTC, datetime
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.sql.dml import Insert

from app.core.auth import require_auth
from app.db.bootstrap_admin import bootstrap_admin
from app.services.users import DuplicateEmailError, create_user
from app.core.passwords import verify_password
from app.core.rate_limit import limiter
from app.db.database import get_db
from app.main import app
from app.models.domain import (
    AuditLog,
    Role,
    User,
    UserRole,
    UserSession,
    Workspace,
    WorkspaceMembership,
)
from app.schemas.auth import Principal
from tests.identity_doubles import FakeQuery, JoinedRow, matches_criterion

ADMIN_PASSWORD = "administrator-set-password"
ROLE_IDS = {
    "admin": UUID("00000000-0000-0000-0000-0000000000a1"),
    "scientist": UUID("00000000-0000-0000-0000-0000000000a2"),
    "technician": UUID("00000000-0000-0000-0000-0000000000a3"),
    "viewer": UUID("00000000-0000-0000-0000-0000000000a4"),
}


class _Probe:
    """Row stand-in used to assert a criterion really is the equality it looks like."""

    def __init__(self, **fields):
        self.__dict__.update(fields)


class _RoleNameQuery:
    """Stands in for the ``Role.name`` join principal resolution runs."""

    def __init__(self, db):
        self.db = db
        self.user_id = None

    def join(self, *_args, **_kwargs):
        return self

    def filter(self, *criteria):
        for criterion in criteria:
            if getattr(getattr(criterion, "left", None), "key", None) == "user_id":
                assert matches_criterion(_Probe(user_id=criterion.right.value), criterion)
                self.user_id = criterion.right.value
        return self

    def order_by(self, *_args):
        return self

    def all(self):
        return [(name,) for name in sorted(self.db.role_names_for_user(self.user_id))]


class _WorkspaceAccessQuery:
    """Stands in for the membership join, evaluating the query's own criteria."""

    def __init__(self, db):
        self.db = db
        self.criteria = []

    def join(self, *_args, **_kwargs):
        return self

    def filter(self, *criteria):
        self.criteria.extend(criteria)
        return self

    def order_by(self, *_args):
        return self

    def all(self):
        rows = []
        for membership in self.db.tables[WorkspaceMembership]:
            workspace = self.db.get(Workspace, membership.workspace_id)
            if workspace is None:
                continue
            candidate = JoinedRow(
                workspace_memberships=membership,
                workspaces=workspace,
            )
            if not all(matches_criterion(candidate, c) for c in self.criteria):
                continue
            rows.append((workspace, self.db.role_name(membership.role_id)))
        return rows


class FakeIdentityDB:
    """In-memory stand-in for the identity tables the user surface writes."""

    def __init__(
        self,
        users=None,
        user_roles=None,
        workspaces=None,
        memberships=None,
        roles=None,
        flush_error=None,
    ):
        vocabulary = [Role(id=role_id, name=name) for name, role_id in ROLE_IDS.items()]
        self.tables = {
            User: list(users or []),
            Role: vocabulary if roles is None else list(roles),
            UserRole: list(user_roles or []),
            Workspace: list(workspaces or []),
            WorkspaceMembership: list(memberships or []),
            UserSession: [],
        }
        self._pending = []
        self.flush_error = flush_error
        self.committed = 0
        self.rolled_back = 0
        self.audit_rows = []

    def begin_nested(self):
        return nullcontext()

    def execute(self, statement):
        if not isinstance(statement, Insert) or statement.table.name != AuditLog.__tablename__:
            raise AssertionError(f"Unexpected statement against the identity double: {statement}")
        self.audit_rows.append(dict(statement.compile().params))

    def query(self, *entities):
        # Never compare mapped attributes with ``==`` here: that builds a SQL
        # expression instead of answering a question about the arguments.
        first = entities[0]
        if not isinstance(first, type):
            return _RoleNameQuery(self)
        if len(entities) > 1:
            return _WorkspaceAccessQuery(self)
        return FakeQuery(self.tables[first])

    def get(self, model, object_id):
        return next((row for row in self.tables[model] if row.id == object_id), None)

    def add(self, obj):
        self._pending.append(obj)

    def flush(self):
        if self.flush_error is not None:
            error, self.flush_error = self.flush_error, None
            raise error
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

    def role_name(self, role_id):
        return next((role.name for role in self.tables[Role] if role.id == role_id), "unknown")

    def role_names_for_user(self, user_id):
        return [
            self.role_name(assignment.role_id)
            for assignment in self.tables[UserRole]
            if assignment.user_id == user_id
        ]


def _workspace(slug: str = "lab") -> Workspace:
    return Workspace(id=uuid4(), slug=slug, name=slug.title(), status="active")


def _user(email: str = "member@example.com", is_active: bool = True) -> User:
    return User(
        id=uuid4(),
        email=email,
        display_name="Existing Member",
        password_hash=None,
        is_active=is_active,
    )


def _principal(platform_roles: list[str], registered: bool = True) -> Principal:
    return Principal(
        id=uuid4(),
        display_name="caller",
        principal_type="user",
        roles=platform_roles,
        platform_roles=platform_roles,
        registered=registered,
    )


@pytest.fixture(autouse=True)
def _enforcement_on(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    monkeypatch.setenv("AUTH_MODE", "jwt")
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("JWT_SECRET", "user-admin-suite-secret-of-enough-length")


@pytest.fixture(autouse=True)
def _rate_limiter_disabled():
    previous = limiter.enabled
    limiter.enabled = False
    yield
    limiter.enabled = previous


@pytest.fixture
def users_client():
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()


def _as_admin(db: FakeIdentityDB) -> None:
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_auth] = lambda: _principal(["admin"])


def test_list_users_reports_roles_and_memberships(users_client: TestClient):
    workspace = _workspace()
    user = _user()
    db = FakeIdentityDB(
        users=[user],
        user_roles=[UserRole(user_id=user.id, role_id=ROLE_IDS["scientist"])],
        workspaces=[workspace],
        memberships=[
            WorkspaceMembership(
                id=uuid4(),
                workspace_id=workspace.id,
                user_id=user.id,
                role_id=ROLE_IDS["technician"],
                is_active=True,
            )
        ],
    )
    _as_admin(db)

    response = users_client.get("/api/users")

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    entry = body["users"][0]
    assert entry["email"] == user.email
    assert entry["platform_roles"] == ["scientist"]
    assert entry["memberships"] == [
        {
            "workspace_id": str(workspace.id),
            "workspace_slug": workspace.slug,
            "workspace_name": workspace.name,
            "role": "technician",
            "is_active": True,
        }
    ]


def test_no_user_response_ever_carries_the_password_hash(users_client: TestClient):
    workspace = _workspace()
    user = _user()
    user.password_hash = "$argon2id$v=19$m=65536,t=3,p=4$stored-hash"
    db = FakeIdentityDB(users=[user], workspaces=[workspace])
    _as_admin(db)

    responses = [
        users_client.get("/api/users"),
        users_client.post(
            "/api/users",
            json={
                "email": "new@example.com",
                "display_name": "New Person",
                "password": ADMIN_PASSWORD,
            },
        ),
        users_client.patch(f"/api/users/{user.id}", json={"display_name": "Renamed"}),
        users_client.post(
            f"/api/users/{user.id}/memberships",
            json={"workspace_id": str(workspace.id), "role": "viewer"},
        ),
        users_client.delete(f"/api/users/{user.id}/memberships/{workspace.id}"),
    ]

    for response in responses:
        assert response.status_code in (200, 201), response.text
        assert "password_hash" not in response.text
        assert "argon2" not in response.text


def test_create_user_stores_a_verifiable_hash(users_client: TestClient):
    db = FakeIdentityDB()
    _as_admin(db)

    response = users_client.post(
        "/api/users",
        json={
            "email": "  New.Person@Example.COM ",
            "display_name": "New Person",
            "password": ADMIN_PASSWORD,
            "platform_roles": ["scientist"],
        },
    )

    assert response.status_code == 201
    assert response.json()["email"] == "new.person@example.com"
    assert response.json()["platform_roles"] == ["scientist"]
    created = db.tables[User][0]
    assert created.password_hash != ADMIN_PASSWORD
    assert verify_password(ADMIN_PASSWORD, created.password_hash)
    assert db.committed == 1


def test_a_created_user_can_immediately_sign_in(users_client: TestClient):
    db = FakeIdentityDB()
    _as_admin(db)
    created = users_client.post(
        "/api/users",
        json={
            "email": "new.person@example.com",
            "display_name": "New Person",
            "password": ADMIN_PASSWORD,
            "platform_roles": ["scientist"],
        },
    )
    assert created.status_code == 201
    app.dependency_overrides.pop(require_auth)

    signed_in = users_client.post(
        "/api/auth/login",
        json={"email": "New.Person@example.com", "password": ADMIN_PASSWORD},
    )

    assert signed_in.status_code == 200
    assert signed_in.json()["id"] == created.json()["id"]
    assert signed_in.json()["platform_roles"] == ["scientist"]


def test_create_user_rejects_a_duplicate_email(users_client: TestClient):
    existing = _user("taken@example.com")
    db = FakeIdentityDB(users=[existing])
    _as_admin(db)

    response = users_client.post(
        "/api/users",
        json={
            "email": "TAKEN@example.com",
            "display_name": "Impostor",
            "password": ADMIN_PASSWORD,
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == {"code": "email_already_exists"}
    assert len(db.tables[User]) == 1


def test_create_user_rejects_an_unknown_platform_role(users_client: TestClient):
    db = FakeIdentityDB()
    _as_admin(db)

    response = users_client.post(
        "/api/users",
        json={
            "email": "new@example.com",
            "display_name": "New Person",
            "password": ADMIN_PASSWORD,
            "platform_roles": ["superuser"],
        },
    )

    assert response.status_code == 422
    assert db.tables[User] == []


def test_create_user_rejects_a_password_below_the_policy_floor(users_client: TestClient):
    db = FakeIdentityDB()
    _as_admin(db)

    response = users_client.post(
        "/api/users",
        json={"email": "new@example.com", "display_name": "New Person", "password": "short"},
    )

    assert response.status_code == 422


def test_patch_sets_a_new_password(users_client: TestClient):
    user = _user()
    db = FakeIdentityDB(users=[user])
    _as_admin(db)

    response = users_client.patch(
        f"/api/users/{user.id}",
        json={"password": "a-brand-new-password"},
    )

    assert response.status_code == 200
    assert verify_password("a-brand-new-password", user.password_hash)
    assert db.committed == 1


def test_patch_deactivates_without_touching_other_fields(users_client: TestClient):
    user = _user()
    db = FakeIdentityDB(users=[user])
    _as_admin(db)

    response = users_client.patch(f"/api/users/{user.id}", json={"is_active": False})

    assert response.status_code == 200
    assert response.json()["is_active"] is False
    assert user.display_name == "Existing Member"
    assert user.password_hash is None


def test_patch_rejects_an_empty_update(users_client: TestClient):
    user = _user()
    _as_admin(FakeIdentityDB(users=[user]))

    response = users_client.patch(f"/api/users/{user.id}", json={})

    assert response.status_code == 422


def test_patch_reports_an_unknown_user(users_client: TestClient):
    _as_admin(FakeIdentityDB())

    response = users_client.patch(f"/api/users/{uuid4()}", json={"is_active": False})

    assert response.status_code == 404
    assert response.json()["detail"] == {"code": "user_not_found"}


def test_assign_membership_grants_workspace_access(users_client: TestClient):
    workspace = _workspace()
    user = _user()
    db = FakeIdentityDB(users=[user], workspaces=[workspace])
    _as_admin(db)

    response = users_client.post(
        f"/api/users/{user.id}/memberships",
        json={"workspace_id": str(workspace.id), "role": "scientist"},
    )

    assert response.status_code == 200
    assert response.json()["memberships"] == [
        {
            "workspace_id": str(workspace.id),
            "workspace_slug": workspace.slug,
            "workspace_name": workspace.name,
            "role": "scientist",
            "is_active": True,
        }
    ]


def test_assign_membership_shows_up_in_that_users_auth_me(users_client: TestClient):
    workspace = _workspace()
    user = _user()
    db = FakeIdentityDB(users=[user], workspaces=[workspace])
    _as_admin(db)
    granted = users_client.post(
        f"/api/users/{user.id}/memberships",
        json={"workspace_id": str(workspace.id), "role": "scientist"},
    )
    assert granted.status_code == 200

    app.dependency_overrides[require_auth] = lambda: Principal(
        id=user.id,
        display_name=user.display_name,
        principal_type="user",
        roles=[],
        platform_roles=[],
    )
    principal = users_client.get("/api/auth/me")

    assert principal.status_code == 200
    assert principal.json()["workspaces"] == [
        {
            "id": str(workspace.id),
            "slug": workspace.slug,
            "name": workspace.name,
            "role": "scientist",
        }
    ]


def test_assign_membership_reactivates_a_revoked_row(users_client: TestClient):
    workspace = _workspace()
    user = _user()
    revoked = WorkspaceMembership(
        id=uuid4(),
        workspace_id=workspace.id,
        user_id=user.id,
        role_id=ROLE_IDS["viewer"],
        is_active=False,
    )
    db = FakeIdentityDB(users=[user], workspaces=[workspace], memberships=[revoked])
    _as_admin(db)

    response = users_client.post(
        f"/api/users/{user.id}/memberships",
        json={"workspace_id": str(workspace.id), "role": "admin"},
    )

    assert response.status_code == 200
    assert len(db.tables[WorkspaceMembership]) == 1
    assert revoked.is_active is True
    assert revoked.role_id == ROLE_IDS["admin"]


def test_assign_membership_reports_an_unknown_workspace(users_client: TestClient):
    user = _user()
    db = FakeIdentityDB(users=[user])
    _as_admin(db)

    response = users_client.post(
        f"/api/users/{user.id}/memberships",
        json={"workspace_id": str(uuid4()), "role": "viewer"},
    )

    assert response.status_code == 404
    assert response.json()["detail"] == {"code": "workspace_not_found"}
    assert db.tables[WorkspaceMembership] == []


def test_assign_membership_rejects_a_role_outside_the_ladder(users_client: TestClient):
    workspace = _workspace()
    user = _user()
    _as_admin(FakeIdentityDB(users=[user], workspaces=[workspace]))

    response = users_client.post(
        f"/api/users/{user.id}/memberships",
        json={"workspace_id": str(workspace.id), "role": "owner"},
    )

    assert response.status_code == 422


def test_revoke_membership_deactivates_rather_than_deleting(users_client: TestClient):
    workspace = _workspace()
    user = _user()
    membership = WorkspaceMembership(
        id=uuid4(),
        workspace_id=workspace.id,
        user_id=user.id,
        role_id=ROLE_IDS["scientist"],
        is_active=True,
    )
    db = FakeIdentityDB(users=[user], workspaces=[workspace], memberships=[membership])
    _as_admin(db)

    response = users_client.delete(f"/api/users/{user.id}/memberships/{workspace.id}")

    assert response.status_code == 200
    assert len(db.tables[WorkspaceMembership]) == 1
    assert membership.is_active is False
    assert response.json()["memberships"][0]["is_active"] is False


def test_revoke_membership_reports_a_missing_grant(users_client: TestClient):
    workspace = _workspace()
    user = _user()
    _as_admin(FakeIdentityDB(users=[user], workspaces=[workspace]))

    response = users_client.delete(f"/api/users/{user.id}/memberships/{workspace.id}")

    assert response.status_code == 404
    assert response.json()["detail"] == {"code": "membership_not_found"}


@pytest.mark.parametrize(
    "request_kwargs",
    [
        {"method": "GET", "url": "/api/users"},
        {"method": "POST", "url": "/api/users", "json": {}},
        {"method": "PATCH", "url": f"/api/users/{uuid4()}", "json": {"is_active": False}},
        {
            "method": "POST",
            "url": f"/api/users/{uuid4()}/memberships",
            "json": {"workspace_id": str(uuid4()), "role": "viewer"},
        },
        {"method": "DELETE", "url": f"/api/users/{uuid4()}/memberships/{uuid4()}"},
    ],
)
def test_a_non_admin_is_refused(users_client: TestClient, request_kwargs: dict):
    app.dependency_overrides[get_db] = lambda: FakeIdentityDB()
    app.dependency_overrides[require_auth] = lambda: _principal(["scientist"])

    response = users_client.request(**request_kwargs)

    assert response.status_code == 403
    assert response.json()["detail"] == {"code": "platform_admin_required"}


@pytest.mark.parametrize(
    "caller",
    [
        pytest.param(lambda: _principal(["scientist"]), id="registered-non-admin"),
        pytest.param(lambda: _principal(["admin"], registered=False), id="unregistered-admin"),
    ],
)
def test_a_non_admin_is_refused_while_enforcement_is_disabled(
    users_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    caller,
):
    """Sole test of the `registered` half: with the flag on the staged dependency refuses first."""
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "false")
    app.dependency_overrides[get_db] = lambda: FakeIdentityDB()
    app.dependency_overrides[require_auth] = caller

    response = users_client.get("/api/users")

    assert response.status_code == 403
    assert response.json()["detail"] == {"code": "platform_admin_required"}


def test_an_unregistered_principal_is_refused(users_client: TestClient):
    app.dependency_overrides[get_db] = lambda: FakeIdentityDB()
    app.dependency_overrides[require_auth] = lambda: _principal(["admin"], registered=False)

    response = users_client.get("/api/users")

    assert response.status_code == 403


def test_patch_rejects_an_explicit_null(users_client: TestClient):
    user = _user()
    db = FakeIdentityDB(users=[user])
    _as_admin(db)

    response = users_client.patch(f"/api/users/{user.id}", json={"password": None})

    assert response.status_code == 422
    assert user.password_hash is None
    assert db.committed == 0


def test_patch_refuses_a_field_it_does_not_implement(users_client: TestClient):
    user = _user()
    db = FakeIdentityDB(users=[user])
    _as_admin(db)

    response = users_client.patch(
        f"/api/users/{user.id}",
        json={"display_name": "Renamed", "platform_roles": ["admin"]},
    )

    assert response.status_code == 422
    assert user.display_name == "Existing Member"


def test_create_user_refuses_an_unknown_field(users_client: TestClient):
    db = FakeIdentityDB()
    _as_admin(db)

    response = users_client.post(
        "/api/users",
        json={
            "email": "new@example.com",
            "display_name": "New Person",
            "password": ADMIN_PASSWORD,
            "is_platform_admin": True,
        },
    )

    assert response.status_code == 422
    assert db.tables[User] == []


def test_a_rejected_password_is_not_echoed_back(users_client: TestClient):
    _as_admin(FakeIdentityDB())
    # Not a substring of any pydantic error type or message.
    weak = "Tr0ub4dor"

    response = users_client.post(
        "/api/users",
        json={"email": "new@example.com", "display_name": "New Person", "password": weak},
    )

    assert response.status_code == 422
    assert weak not in response.text
    assert "password" in response.text


def test_a_rejected_non_secret_field_is_still_echoed_back(users_client: TestClient):
    _as_admin(FakeIdentityDB())

    response = users_client.post(
        "/api/users",
        json={"email": "no-at-sign", "display_name": "New Person", "password": ADMIN_PASSWORD},
    )

    assert response.status_code == 422
    assert "no-at-sign" in response.text


@pytest.fixture
def two_accounts():
    """Two users in two workspaces: with one row, a dropped `user_id` filter is invisible."""
    alice, bob = _user("alice@example.com"), _user("bob@example.com")
    lab, annex = _workspace("lab"), _workspace("annex")
    db = FakeIdentityDB(
        users=[alice, bob],
        user_roles=[
            UserRole(user_id=alice.id, role_id=ROLE_IDS["scientist"]),
            UserRole(user_id=bob.id, role_id=ROLE_IDS["viewer"]),
        ],
        workspaces=[lab, annex],
        memberships=[
            WorkspaceMembership(
                id=uuid4(),
                workspace_id=lab.id,
                user_id=alice.id,
                role_id=ROLE_IDS["technician"],
                is_active=True,
            ),
            WorkspaceMembership(
                id=uuid4(),
                workspace_id=lab.id,
                user_id=bob.id,
                role_id=ROLE_IDS["viewer"],
                is_active=True,
            ),
        ],
    )
    return db, alice, bob, lab, annex


def test_the_directory_keeps_each_account_to_its_own_roles(
    users_client: TestClient,
    two_accounts,
):
    db, alice, bob, _lab, _annex = two_accounts
    _as_admin(db)

    body = users_client.get("/api/users").json()

    by_email = {entry["email"]: entry for entry in body["users"]}
    assert by_email[alice.email]["platform_roles"] == ["scientist"]
    assert by_email[bob.email]["platform_roles"] == ["viewer"]


def test_the_directory_keeps_each_account_to_its_own_memberships(
    users_client: TestClient,
    two_accounts,
):
    db, alice, bob, lab, _annex = two_accounts
    _as_admin(db)

    body = users_client.get("/api/users").json()

    by_email = {entry["email"]: entry for entry in body["users"]}
    assert [m["role"] for m in by_email[alice.email]["memberships"]] == ["technician"]
    assert [m["role"] for m in by_email[bob.email]["memberships"]] == ["viewer"]
    assert {m["workspace_id"] for m in by_email[alice.email]["memberships"]} == {str(lab.id)}


def test_revoking_one_membership_leaves_the_other_account_alone(
    users_client: TestClient,
    two_accounts,
):
    """Acts on the second account: a writer taking the first matching row would revoke Alice."""
    db, alice, bob, lab, _annex = two_accounts
    _as_admin(db)

    response = users_client.delete(f"/api/users/{bob.id}/memberships/{lab.id}")

    assert response.status_code == 200
    by_user = {m.user_id: m for m in db.tables[WorkspaceMembership]}
    assert by_user[bob.id].is_active is False
    assert by_user[alice.id].is_active is True


def test_patching_one_account_leaves_the_other_alone(
    users_client: TestClient,
    two_accounts,
):
    db, alice, bob, _lab, _annex = two_accounts
    _as_admin(db)

    response = users_client.patch(
        f"/api/users/{bob.id}",
        json={"password": "a-brand-new-password"},
    )

    assert response.status_code == 200
    assert response.json()["id"] == str(bob.id)
    assert verify_password("a-brand-new-password", bob.password_hash)
    assert alice.password_hash is None


def test_assigning_a_membership_targets_only_the_named_account(
    users_client: TestClient,
    two_accounts,
):
    db, alice, bob, _lab, annex = two_accounts
    _as_admin(db)

    response = users_client.post(
        f"/api/users/{bob.id}/memberships",
        json={"workspace_id": str(annex.id), "role": "admin"},
    )

    assert response.status_code == 200
    assert response.json()["id"] == str(bob.id)
    annex_members = [
        m for m in db.tables[WorkspaceMembership] if m.workspace_id == annex.id
    ]
    assert [m.user_id for m in annex_members] == [bob.id]
    assert {m["workspace_slug"] for m in response.json()["memberships"]} == {"lab", "annex"}
    assert alice.id not in {m.user_id for m in annex_members}


def test_re_roling_one_account_does_not_re_role_another(
    users_client: TestClient,
    two_accounts,
):
    db, alice, bob, lab, _annex = two_accounts
    _as_admin(db)

    response = users_client.post(
        f"/api/users/{bob.id}/memberships",
        json={"workspace_id": str(lab.id), "role": "admin"},
    )

    assert response.status_code == 200
    by_user = {m.user_id: m for m in db.tables[WorkspaceMembership]}
    assert by_user[bob.id].role_id == ROLE_IDS["admin"]
    assert by_user[alice.id].role_id == ROLE_IDS["technician"]
    assert len(db.tables[WorkspaceMembership]) == 2


def test_account_management_refuses_a_cross_origin_browser_request(users_client: TestClient):
    db = FakeIdentityDB()
    _as_admin(db)

    response = users_client.post(
        "/api/users",
        json={
            "email": "new@example.com",
            "display_name": "New Person",
            "password": ADMIN_PASSWORD,
        },
        headers={"Origin": "https://evil.example"},
    )

    assert response.status_code == 403
    assert response.json()["detail"] == {"code": "untrusted_origin"}
    assert db.tables[User] == []


def test_account_management_allows_the_deployments_own_origin(users_client: TestClient):
    db = FakeIdentityDB()
    _as_admin(db)

    response = users_client.get("/api/users", headers={"Origin": "http://testserver"})

    assert response.status_code == 200


def test_deactivating_an_account_is_recorded(
    users_client: TestClient,
    caplog: pytest.LogCaptureFixture,
):
    user = _user()
    db = FakeIdentityDB(users=[user])
    _as_admin(db)

    with caplog.at_level("INFO"):
        response = users_client.patch(f"/api/users/{user.id}", json={"is_active": False})

    assert response.status_code == 200
    assert f"Updated user {user.id}" in caplog.text
    assert "is_active=False" in caplog.text
    [row] = db.audit_rows
    assert (row["action"], row["target_type"], row["target_id"]) == (
        "update",
        "user",
        str(user.id),
    )
    assert row["actor"] == "caller"
    assert row["before_json"]["is_active"] is True
    assert row["after_json"]["is_active"] is False
    assert "password_hash" not in row["after_json"]
    assert row["workspace_id"] is None


def _live_session(user_id) -> UserSession:
    return UserSession(id=uuid4(), user_id=user_id, current_token_id=uuid4().hex)


def test_setting_a_password_revokes_every_live_session(users_client: TestClient):
    user = _user()
    other = _user("other@example.com")
    mine, mine_too, theirs = _live_session(user.id), _live_session(user.id), _live_session(other.id)
    already = UserSession(
        id=uuid4(),
        user_id=user.id,
        current_token_id="x",
        revoked_at=datetime.now(UTC),
        revoked_reason="logout",
    )
    db = FakeIdentityDB(users=[user, other])
    db.tables[UserSession] = [mine, mine_too, theirs, already]
    _as_admin(db)

    response = users_client.patch(f"/api/users/{user.id}", json={"password": ADMIN_PASSWORD})

    assert response.status_code == 200, response.text
    assert mine.revoked_reason == "password_changed" and mine.revoked_at is not None
    assert mine_too.revoked_reason == "password_changed"
    assert theirs.revoked_at is None
    assert already.revoked_reason == "logout"


def test_deactivating_an_account_revokes_its_sessions(users_client: TestClient):
    user = _user()
    session = _live_session(user.id)
    db = FakeIdentityDB(users=[user])
    db.tables[UserSession] = [session]
    _as_admin(db)

    response = users_client.patch(f"/api/users/{user.id}", json={"is_active": False})

    assert response.status_code == 200, response.text
    assert session.revoked_reason == "deactivated"


def test_renaming_an_account_leaves_its_sessions_alone(users_client: TestClient):
    user = _user()
    session = _live_session(user.id)
    db = FakeIdentityDB(users=[user])
    db.tables[UserSession] = [session]
    _as_admin(db)

    response = users_client.patch(f"/api/users/{user.id}", json={"display_name": "Renamed"})

    assert response.status_code == 200, response.text
    assert session.revoked_at is None


def test_creating_an_account_is_recorded_in_the_audit_chain(users_client: TestClient):
    db = FakeIdentityDB()
    _as_admin(db)

    response = users_client.post(
        "/api/users",
        json={
            "email": "new.person@example.com",
            "display_name": "New Person",
            "password": ADMIN_PASSWORD,
            "platform_roles": ["scientist"],
        },
    )

    assert response.status_code == 201
    [created] = db.tables[User]
    [row] = db.audit_rows
    assert (row["action"], row["target_type"], row["target_id"]) == (
        "create",
        "user",
        str(created.id),
    )
    assert row["after_json"]["platform_roles"] == ["scientist"]
    assert row["after_json"]["via"] == "admin_create"
    assert row["after_json"]["password_set"] is True
    assert ADMIN_PASSWORD not in str(row["after_json"])


def test_membership_changes_are_recorded_in_the_audit_chain(users_client: TestClient):
    user = _user()
    workspace = _workspace()
    db = FakeIdentityDB(users=[user], workspaces=[workspace])
    _as_admin(db)

    granted = users_client.post(
        f"/api/users/{user.id}/memberships",
        json={"workspace_id": str(workspace.id), "role": "scientist"},
    )
    assert granted.status_code == 200, granted.text
    revoked = users_client.delete(f"/api/users/{user.id}/memberships/{workspace.id}")
    assert revoked.status_code == 200, revoked.text

    grant_row, revoke_row = db.audit_rows
    assert grant_row["after_json"] == {
        "event": "membership_assigned",
        "workspace_id": str(workspace.id),
        "role": "scientist",
    }
    assert revoke_row["after_json"] == {
        "event": "membership_revoked",
        "workspace_id": str(workspace.id),
        "role": None,
    }
    assert {row["target_id"] for row in db.audit_rows} == {str(user.id)}


def test_create_user_reports_a_role_the_database_does_not_have(users_client: TestClient):
    db = FakeIdentityDB(roles=[])
    _as_admin(db)

    response = users_client.post(
        "/api/users",
        json={
            "email": "new@example.com",
            "display_name": "New Person",
            "password": ADMIN_PASSWORD,
            "platform_roles": ["scientist"],
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "unknown_role"
    assert db.tables[User] == []


def test_assign_membership_reports_a_role_the_database_does_not_have(
    users_client: TestClient,
):
    workspace = _workspace()
    user = _user()
    db = FakeIdentityDB(users=[user], workspaces=[workspace], roles=[])
    _as_admin(db)

    response = users_client.post(
        f"/api/users/{user.id}/memberships",
        json={"workspace_id": str(workspace.id), "role": "viewer"},
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "unknown_role"
    assert db.tables[WorkspaceMembership] == []


@pytest.mark.integration
def test_the_write_surface_against_a_real_database(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    """Drive create, patch, grant, and revoke against real Postgres (unique index, flush)."""
    monkeypatch.setenv("AUTH_MODE", "jwt")
    # development so the session cookies are not Secure — the TestClient speaks
    # plain HTTP and would never send them back otherwise.
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("JWT_SECRET", "users-integration-secret-of-enough-length")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")

    engine = create_engine(guarded_database.migration_database_url)
    try:
        with Session(engine) as db:
            admin = bootstrap_admin(
                db,
                email="operator@example.com",
                password_provider=lambda: "first-administrator-password",
            )
    finally:
        engine.dispose()

    member_password = "member-initial-password"
    with TestClient(app) as client:
        signed_in = client.post(
            "/api/auth/login",
            json={"email": "operator@example.com", "password": "first-administrator-password"},
        )
        assert signed_in.status_code == 200, signed_in.text

        created = client.post(
            "/api/users",
            json={
                "email": "Member@Example.com",
                "display_name": "New Member",
                "password": member_password,
                "platform_roles": ["scientist"],
            },
        )
        assert created.status_code == 201, created.text
        member_id = created.json()["id"]
        assert created.json()["email"] == "member@example.com"
        assert created.json()["platform_roles"] == ["scientist"]
        assert "password_hash" not in created.text

        duplicate = client.post(
            "/api/users",
            json={
                "email": "member@example.com",
                "display_name": "Impostor",
                "password": member_password,
            },
        )
        assert duplicate.status_code == 409
        assert duplicate.json()["detail"] == {"code": "email_already_exists"}

        # Skip the pre-check so the flush reaches the real unique index, the only branch that
        # catches a concurrent create; a double can never raise that IntegrityError. `patch`,
        # not monkeypatch: `monkeypatch.undo()` would also revert this test's environment.
        with patch("app.services.users._address_taken", return_value=False):
            raced = client.post(
                "/api/users",
                json={
                    "email": "member@example.com",
                    "display_name": "Racer",
                    "password": member_password,
                },
            )
        assert raced.status_code == 409, raced.text
        assert raced.json()["detail"] == {"code": "email_already_exists"}

        granted = client.post(
            f"/api/users/{member_id}/memberships",
            json={"workspace_id": str(admin.workspace_id), "role": "technician"},
        )
        assert granted.status_code == 200, granted.text
        assert [m["role"] for m in granted.json()["memberships"]] == ["technician"]

        renamed = client.patch(
            f"/api/users/{member_id}",
            json={"display_name": "Renamed Member", "password": "member-rotated-password"},
        )
        assert renamed.status_code == 200, renamed.text
        assert renamed.json()["display_name"] == "Renamed Member"

        directory = client.get("/api/users")
        assert directory.status_code == 200
        assert "password_hash" not in directory.text
        assert {entry["email"] for entry in directory.json()["users"]} == {
            "operator@example.com",
            "member@example.com",
        }

        revoked = client.delete(
            f"/api/users/{member_id}/memberships/{admin.workspace_id}"
        )
        assert revoked.status_code == 200, revoked.text
        assert revoked.json()["memberships"][0]["is_active"] is False

    with TestClient(app) as member_client:
        stale = member_client.post(
            "/api/auth/login",
            json={"email": "member@example.com", "password": member_password},
        )
        assert stale.status_code == 401, "the replaced password must stop working"

        member = member_client.post(
            "/api/auth/login",
            json={"email": "member@example.com", "password": "member-rotated-password"},
        )
        assert member.status_code == 200, member.text
        assert member.json()["display_name"] == "Renamed Member"
        assert member.json()["workspaces"] == [], "a revoked membership grants nothing"

        assert member_client.get("/api/users").status_code == 403


@pytest.mark.parametrize(
    "body",
    [
        pytest.param({"password": "Tr0ub4dorHorse", "display_name": None}, id="model-validator"),
        pytest.param({"password": "Tr0ub4dorHorse", "is_active": None}, id="model-validator-flag"),
        pytest.param(
            {"password": "Tr0ub4dorHorse", "platform_roles": ["admin"]}, id="forbidden-extra"
        ),
        pytest.param({"Password": "Tr0ub4dorHorse"}, id="misspelled-key"),
    ],
)
def test_no_validation_error_echoes_a_password(users_client: TestClient, body: dict):
    """A model-level validator reports `loc == ("body",)`, which field-path redaction misses."""
    user = _user()
    _as_admin(FakeIdentityDB(users=[user]))

    response = users_client.patch(f"/api/users/{user.id}", json=body)

    assert response.status_code == 422
    assert "Tr0ub4dorHorse" not in response.text


@pytest.mark.parametrize(
    "field",
    [
        "confirm_password",
        "password_confirmation",
        "new_password",
        "current_password",
        "passwordConfirm",
        "passwd",
        "pwd",
    ],
)
def test_a_credential_under_a_neighbouring_name_is_not_echoed(
    users_client: TestClient,
    field: str,
):
    _as_admin(FakeIdentityDB())
    secret = "Tr0ub4dorHorse-CORRECT"

    response = users_client.post(
        "/api/users",
        json={
            "email": "new@example.com",
            "display_name": "New Person",
            "password": ADMIN_PASSWORD,
            field: secret,
        },
    )

    assert response.status_code == 422
    assert secret not in response.text


def test_masking_leaves_ordinary_field_names_alone(users_client: TestClient):
    _as_admin(FakeIdentityDB())

    response = users_client.post(
        "/api/users",
        json={
            "email": "not-an-address",
            "display_name": "New Person",
            "password": ADMIN_PASSWORD,
        },
    )

    assert response.status_code == 422
    assert "not-an-address" in response.text


def _as_member(user: User) -> None:
    """Answer as the member themselves, so /auth/me resolves their own access."""
    app.dependency_overrides[require_auth] = lambda: Principal(
        id=user.id,
        display_name=user.display_name,
        principal_type="user",
        roles=[],
        platform_roles=[],
    )


def test_a_revoked_membership_grants_no_workspace_access(users_client: TestClient):
    workspace = _workspace()
    user = _user()
    db = FakeIdentityDB(
        users=[user],
        workspaces=[workspace],
        memberships=[
            WorkspaceMembership(
                id=uuid4(),
                workspace_id=workspace.id,
                user_id=user.id,
                role_id=ROLE_IDS["scientist"],
                is_active=False,
            )
        ],
    )
    app.dependency_overrides[get_db] = lambda: db
    _as_member(user)

    response = users_client.get("/api/auth/me")

    assert response.status_code == 200
    assert response.json()["workspaces"] == []
    assert response.json()["active_workspace"] is None


@pytest.mark.parametrize("status", ["archived", "quarantined"])
def test_a_workspace_that_is_not_active_grants_no_access(
    users_client: TestClient,
    status: str,
):
    workspace = _workspace()
    workspace.status = status
    user = _user()
    db = FakeIdentityDB(
        users=[user],
        workspaces=[workspace],
        memberships=[
            WorkspaceMembership(
                id=uuid4(),
                workspace_id=workspace.id,
                user_id=user.id,
                role_id=ROLE_IDS["scientist"],
                is_active=True,
            )
        ],
    )
    app.dependency_overrides[get_db] = lambda: db
    _as_member(user)

    response = users_client.get("/api/auth/me")

    assert response.status_code == 200
    assert response.json()["workspaces"] == []


def test_a_principal_sees_only_its_own_memberships(users_client: TestClient, two_accounts):
    db, alice, bob, lab, annex = two_accounts
    db.tables[WorkspaceMembership].append(
        WorkspaceMembership(
            id=uuid4(),
            workspace_id=annex.id,
            user_id=alice.id,
            role_id=ROLE_IDS["admin"],
            is_active=True,
        )
    )
    app.dependency_overrides[get_db] = lambda: db
    _as_member(bob)

    response = users_client.get("/api/auth/me")

    assert response.status_code == 200
    assert [entry["slug"] for entry in response.json()["workspaces"]] == ["lab"]
    assert response.json()["active_workspace"]["role"] == "viewer"


class _Diagnostic:
    """Stands in for psycopg's error diagnostics."""

    def __init__(self, constraint_name):
        self.constraint_name = constraint_name


class _DriverError(Exception):
    """Stands in for the driver exception SQLAlchemy wraps."""

    def __init__(self, constraint_name):
        super().__init__(constraint_name)
        self.diag = _Diagnostic(constraint_name)


def _integrity_error(constraint_name: str) -> IntegrityError:
    return IntegrityError("INSERT INTO users ...", {}, _DriverError(constraint_name))


def test_a_uniqueness_violation_on_the_address_is_a_duplicate():
    db = FakeIdentityDB(flush_error=_integrity_error("users_email_key"))

    with pytest.raises(DuplicateEmailError):
        create_user(
            db,
            email="new@example.com",
            display_name="New Person",
            password=ADMIN_PASSWORD,
            platform_roles=[],
        )


@pytest.mark.parametrize("constraint", ["user_roles_role_id_fkey", "", None])
def test_any_other_integrity_violation_is_re_raised(constraint):
    db = FakeIdentityDB(flush_error=_integrity_error(constraint))

    with pytest.raises(IntegrityError):
        create_user(
            db,
            email="new@example.com",
            display_name="New Person",
            password=ADMIN_PASSWORD,
            platform_roles=[],
        )


@pytest.mark.parametrize("other_admin", ["absent", "passwordless", "inactive", "workspace_only", "ready"])
def test_deactivation_preserves_an_administrator_who_can_sign_in(users_client, other_admin):
    user = _user("last-admin@example.com")
    user.password_hash = "$argon2id$existing"
    other = _user("other-admin@example.com", is_active=other_admin != "inactive")
    other.password_hash = None if other_admin == "passwordless" else "$argon2id$other"
    grants = [UserRole(user_id=user.id, role_id=ROLE_IDS["admin"])]
    if other_admin not in {"absent", "workspace_only"}:
        grants.append(UserRole(user_id=other.id, role_id=ROLE_IDS["admin"]))
    workspace = _workspace()
    db = FakeIdentityDB(
        users=[user, other],
        user_roles=grants,
        workspaces=[workspace],
        memberships=[WorkspaceMembership(id=uuid4(), workspace_id=workspace.id, user_id=other.id, role_id=ROLE_IDS["admin"], is_active=True)],
    )
    family = UserSession(id=uuid4(), user_id=user.id, current_token_id="current", revoked_at=None)
    db.tables[UserSession].append(family)
    _as_admin(db)
    principal = _principal(["admin"]).model_copy(update={"id": user.id})
    app.dependency_overrides[require_auth] = lambda: principal

    response = users_client.patch(
        f"/api/users/{user.id}",
        json={"is_active": False, "display_name": "Changed", "password": ADMIN_PASSWORD},
    )

    if other_admin == "ready":
        assert response.status_code == 200
        assert user.is_active is False
        assert family.revoked_reason == "password_changed"
    else:
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "last_platform_admin"
        assert "with a password" in response.json()["detail"]["message"]
        assert user.is_active is True
        assert user.display_name == "Existing Member"
        assert user.password_hash == "$argon2id$existing"
        assert family.revoked_at is None
        assert db.committed == 0
        assert db.audit_rows == []
