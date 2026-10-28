"""Golden response conformance for accounts, access requests and credentials."""

from uuid import uuid4

import pytest
from hypothesis import given
from sqlalchemy.orm import Session

from app.core.authorization import active_workspace
from app.models.domain import User
from app.services.access_requests import submit_access_request
from app.services.users import assign_membership
from tests.contract_conformance._harness import (
    authorized_headers, cases, check_case, operations, registered, settings,
)
from tests.factories.platform_admins import create_platform_admin

pytestmark = pytest.mark.integration
OPERATIONS = [op for tag in ("users", "access-requests", "api-tokens", "activity")
              for op in operations(tag=tag)]


@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_users_access(operation, series_study, authed_client, ids, monkeypatch):
    """Exercise generated valid, invalid-body and missing-resource requests."""
    monkeypatch.setenv("FEATURE_AGENT_ACCESS_ENABLED", "true")
    monkeypatch.setenv("JWT_SECRET", "contract-users-access-signing-secret-at-least-32-characters")
    workspace = active_workspace(series_study.actor)
    with Session(series_study.engine) as db:
        admin = create_platform_admin(db, f"contract-admin-{uuid4()}")
        assign_membership(db, db.get(User, admin.id), workspace_id=workspace.id, role_name="admin")
        db.commit()
    if "api-tokens" in operation.path or operation.path == "/api/activity":
        admin = admin.model_copy(update={"active_workspace": workspace.model_copy(update={"role": "admin"})})
    client = authed_client(series_study, admin)
    headers = authorized_headers(admin)

    def target_user():
        with Session(series_study.engine) as db:
            user = User(id=uuid4(), email=f"contract-{uuid4()}@example.test", display_name="Contract target")
            db.add(user)
            db.flush()
            assign_membership(db, user, workspace_id=workspace.id, role_name="viewer")
            db.commit()
            return user.id

    def target_request():
        with Session(series_study.engine) as db:
            row = submit_access_request(db, email=f"contract-{uuid4()}@example.test",
                                        display_name="Contract request", organization=None, reason=None)
            db.commit()
            return row.id

    def target_token():
        response = client.post("/api/api-tokens", headers={**headers, "Idempotency-Key": str(uuid4())},
                               json={"name": "Contract credential", "scopes": ["data:read"],
                                     "role_ceiling": "viewer", "resource_mode": "workspace"})
        assert response.status_code == 201, response.text
        return response.json()["credential"]["id"]

    identifiers = ids(series_study)
    if "user_id" in {p.name for p in operation.path_parameters}:
        identifiers["user_id"] = (str(target_user()), str(uuid4()))
    if "request_id" in {p.name for p in operation.path_parameters}:
        identifiers["request_id"] = (str(target_request()), str(uuid4()))
    if "token_id" in {p.name for p in operation.path_parameters}:
        identifiers["token_id"] = (str(target_token()), str(uuid4()))

    def prepare(case, client):
        case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}
        if "user_id" in (case.path_parameters or {}):
            case.path_parameters["user_id"] = str(target_user())
        if "request_id" in (case.path_parameters or {}):
            case.path_parameters["request_id"] = str(target_request())
        if "token_id" in (case.path_parameters or {}):
            case.path_parameters["token_id"] = str(target_token())

    @settings
    @given(case=cases(operation, identifiers, headers=headers))
    def valid(case):
        check_case(case, client, prepare=prepare)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        check_case(case, client)

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(case, client, invalid_body=True, prepare=prepare)

    valid()
    if operation.path_parameters:
        missing()
    if any(body.is_negatable for body in operation.body):
        invalid()
