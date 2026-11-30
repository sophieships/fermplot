"""Tests for the platform-admin user management API, with workspace enforcement forced on."""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from app.core.auth import require_auth
from app.db.database import get_db
from app.main import app
from app.models.domain import (
    User,
    UserRole,
    Workspace,
    WorkspaceMembership,
)
from app.schemas.auth import Principal
from app.services.users import DuplicateEmailError, create_user
from tests.identity_doubles import ROLE_IDS, FakeIdentityDB, make_user, synthetic_principal

pytestmark = pytest.mark.usefixtures("jwt_session_mode")

ADMIN_PASSWORD = "administrator-set-password"


def _workspace(slug: str = "lab") -> Workspace:
    return Workspace(id=uuid4(), slug=slug, name=slug.title(), status="active")


@pytest.fixture
def users_client():
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()


def _as_admin(db: FakeIdentityDB) -> None:
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_auth] = lambda: synthetic_principal(["admin"])


def test_list_users_reports_roles_and_memberships(users_client: TestClient):
    workspace = _workspace()
    user = make_user()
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


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"platform_roles": ["superuser"]}, id="unknown-platform-role"),
        pytest.param({"is_platform_admin": True}, id="unknown-field"),
        pytest.param({"password": "short"}, id="password-below-the-policy-floor"),
    ],
)
def test_create_user_rejects_a_request_it_cannot_apply(
    users_client: TestClient,
    overrides: dict,
):
    db = FakeIdentityDB()
    _as_admin(db)

    response = users_client.post(
        "/api/users",
        json={
            "email": "new@example.com",
            "display_name": "New Person",
            "password": ADMIN_PASSWORD,
            **overrides,
        },
    )

    assert response.status_code == 422
    assert db.tables[User] == []


def test_assign_membership_rejects_a_role_outside_the_ladder(users_client: TestClient):
    workspace = _workspace()
    user = make_user()
    _as_admin(FakeIdentityDB(users=[user], workspaces=[workspace]))

    response = users_client.post(
        f"/api/users/{user.id}/memberships",
        json={"workspace_id": str(workspace.id), "role": "owner"},
    )

    assert response.status_code == 422


@pytest.mark.parametrize("flag", [0, 1, "false", "true"])
def test_an_account_flag_that_is_not_a_boolean_changes_nothing(
    users_client: TestClient, flag: object
):
    user = make_user()
    _as_admin(FakeIdentityDB(users=[user]))

    response = users_client.patch(f"/api/users/{user.id}", json={"is_active": flag})

    assert response.status_code == 422
    assert user.is_active is True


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
    app.dependency_overrides[require_auth] = lambda: synthetic_principal(["scientist"])

    response = users_client.request(**request_kwargs)

    assert response.status_code == 403
    assert response.json()["detail"] == {"code": "platform_admin_required"}


def test_an_unregistered_principal_is_refused(users_client: TestClient):
    app.dependency_overrides[get_db] = lambda: FakeIdentityDB()
    app.dependency_overrides[require_auth] = lambda: synthetic_principal(
        ["admin"], registered=False
    )

    response = users_client.get("/api/users")

    assert response.status_code == 403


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
    alice, bob = make_user("alice@example.com"), make_user("bob@example.com")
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


def test_the_directory_keeps_each_account_to_its_own_roles_and_memberships(
    users_client: TestClient,
    two_accounts,
):
    db, alice, bob, lab, _annex = two_accounts
    _as_admin(db)

    body = users_client.get("/api/users").json()

    by_email = {entry["email"]: entry for entry in body["users"]}
    assert by_email[alice.email]["platform_roles"] == ["scientist"]
    assert by_email[bob.email]["platform_roles"] == ["viewer"]
    assert [m["role"] for m in by_email[alice.email]["memberships"]] == ["technician"]
    assert [m["role"] for m in by_email[bob.email]["memberships"]] == ["viewer"]
    assert {m["workspace_id"] for m in by_email[alice.email]["memberships"]} == {str(lab.id)}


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
    user = make_user()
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


def _as_member(user: User) -> None:
    """Answer as the member themselves, so /auth/me resolves their own access."""
    app.dependency_overrides[require_auth] = lambda: Principal(
        id=user.id,
        display_name=user.display_name,
        principal_type="user",
        roles=[],
        platform_roles=[],
    )


@pytest.mark.parametrize(
    ("membership_active", "workspace_status"),
    [
        pytest.param(False, "active", id="revoked-membership"),
        pytest.param(True, "archived", id="archived-workspace"),
        pytest.param(True, "quarantined", id="quarantined-workspace"),
    ],
)
def test_an_inactive_membership_or_workspace_grants_no_access(
    users_client: TestClient,
    membership_active: bool,
    workspace_status: str,
):
    workspace = _workspace()
    workspace.status = workspace_status
    user = make_user()
    db = FakeIdentityDB(
        users=[user],
        workspaces=[workspace],
        memberships=[
            WorkspaceMembership(
                id=uuid4(),
                workspace_id=workspace.id,
                user_id=user.id,
                role_id=ROLE_IDS["scientist"],
                is_active=membership_active,
            )
        ],
    )
    app.dependency_overrides[get_db] = lambda: db
    _as_member(user)

    response = users_client.get("/api/auth/me")

    assert response.status_code == 200
    assert response.json()["workspaces"] == []
    assert response.json()["active_workspace"] is None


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
