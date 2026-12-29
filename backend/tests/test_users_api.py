"""The platform-admin user management API, with workspace enforcement forced on.

A refusal without the integration marker never opens a connection: the suite fails any test
that connects to PostgreSQL without it.
"""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from app.db.database import SessionLocal
from app.models.domain import Workspace
from app.services.users import create_user
from tests.factories.access_requests import admin as admin
from tests.factories.access_requests import admin_client as admin_client
from tests.factories.access_requests import commit_workspace
from tests.factories.users import (
    commit_membership,
    commit_user,
    identity_state,
    session_authorization,
)
from tests.factories.users import two_accounts as two_accounts

pytestmark = pytest.mark.usefixtures("jwt_session_mode")

ADMIN_PASSWORD = "administrator-set-password"


@pytest.fixture
def users_client(api_client, principal_factory) -> TestClient:
    """Return a client acting as a platform administrator with no stored identity."""
    return api_client(principal=principal_factory(principal_type="user", platform_roles=["admin"]))


@pytest.mark.core
@pytest.mark.integration
def test_the_directory_keeps_each_account_to_its_own_roles_and_memberships(
    admin_client, two_accounts
):
    response = admin_client.get("/api/users")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == len(body["users"]) == 3
    by_id = {entry["id"]: entry for entry in body["users"]}
    alice, bob = by_id[str(two_accounts.alice)], by_id[str(two_accounts.bob)]
    assert (alice["email"], alice["platform_roles"]) == ("alice@example.com", ["scientist"])
    assert (bob["email"], bob["platform_roles"]) == ("bob@example.com", ["viewer"])
    lab = {
        "workspace_id": str(two_accounts.lab),
        "workspace_slug": "lab",
        "workspace_name": "Lab",
        "is_active": True,
    }
    assert alice["memberships"] == [{**lab, "role": "technician"}]
    assert bob["memberships"] == [{**lab, "role": "viewer"}]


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


def test_assign_membership_rejects_a_role_outside_the_ladder(users_client: TestClient):
    response = users_client.post(
        f"/api/users/{uuid4()}/memberships",
        json={"workspace_id": str(uuid4()), "role": "owner"},
    )

    assert response.status_code == 422


@pytest.mark.parametrize("flag", [0, 1, "false", "true"])
def test_an_account_flag_that_is_not_a_boolean_is_refused(users_client: TestClient, flag: object):
    response = users_client.patch(f"/api/users/{uuid4()}", json={"is_active": flag})

    assert response.status_code == 422


@pytest.mark.core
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
def test_a_non_admin_is_refused(api_client, principal_factory, request_kwargs: dict):
    actor = principal_factory(
        principal_type="user", roles=["scientist"], platform_roles=["scientist"]
    )

    response = api_client(principal=actor).request(**request_kwargs)

    assert response.status_code == 403
    assert response.json()["detail"] == {"code": "platform_admin_required"}


def test_a_rejected_password_is_not_echoed_back(users_client: TestClient):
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
    response = users_client.post(
        "/api/users",
        json={"email": "no-at-sign", "display_name": "New Person", "password": ADMIN_PASSWORD},
    )

    assert response.status_code == 422
    assert "no-at-sign" in response.text


def test_account_management_refuses_a_cross_origin_browser_request(users_client: TestClient):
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


@pytest.mark.integration
def test_account_management_allows_the_deployments_own_origin(admin_client):
    response = admin_client.get("/api/users", headers={"Origin": "http://testserver"})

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
    response = users_client.patch(f"/api/users/{uuid4()}", json=body)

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


@pytest.mark.core
@pytest.mark.integration
@pytest.mark.parametrize(
    ("membership_active", "workspace_status"),
    [
        pytest.param(False, "active", id="revoked-membership"),
        pytest.param(True, "archived", id="archived-workspace"),
        pytest.param(True, "quarantined", id="quarantined-workspace"),
    ],
)
def test_an_inactive_membership_or_workspace_grants_no_access(
    requires_postgres, api_client, membership_active: bool, workspace_status: str
):
    user_id = commit_user()
    workspace_id = commit_workspace("lab", "Lab")
    commit_membership(user_id, workspace_id, "scientist", is_active=membership_active)
    with SessionLocal() as db:
        db.get_one(Workspace, workspace_id).status = workspace_status
        db.commit()
    headers = {"Authorization": session_authorization(user_id)}
    client = api_client()

    response = client.get("/api/auth/me", headers=headers)
    selected = client.get("/api/runs", headers={**headers, "X-Workspace-ID": str(workspace_id)})

    assert response.status_code == 200, response.text
    assert response.json()["workspaces"] == []
    assert response.json()["active_workspace"] is None
    assert (selected.status_code, selected.json()["detail"]) == (
        404,
        {"code": "workspace_not_found"},
    )


@pytest.mark.core
@pytest.mark.integration
def test_a_principal_sees_only_its_own_memberships(api_client, two_accounts):
    commit_membership(two_accounts.alice, two_accounts.annex, "admin")

    response = api_client().get(
        "/api/auth/me", headers={"Authorization": session_authorization(two_accounts.bob)}
    )

    assert response.status_code == 200, response.text
    assert [entry["slug"] for entry in response.json()["workspaces"]] == ["lab"]
    assert response.json()["active_workspace"]["role"] == "viewer"


@pytest.mark.integration
@pytest.mark.parametrize("violated", ["named-check", "not-null"])
def test_an_integrity_violation_that_is_not_the_address_is_re_raised(guarded_database, violated):
    owner = create_engine(guarded_database.migration_database_url)
    with owner.begin() as connection:
        connection.execute(
            text(
                "ALTER TABLE users ADD CONSTRAINT refuse_new_person "
                "CHECK (display_name <> 'New Person')"
                if violated == "named-check"
                else "ALTER TABLE users ADD COLUMN required_later text NOT NULL"
            )
        )
    owner.dispose()
    before = identity_state()

    with SessionLocal() as db, pytest.raises(IntegrityError):
        create_user(
            db,
            email="new@example.com",
            display_name="New Person",
            password=ADMIN_PASSWORD,
            platform_roles=[],
        )

    assert identity_state() == before
