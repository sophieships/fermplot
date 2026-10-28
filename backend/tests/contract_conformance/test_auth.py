"""Golden auth requests through persisted accounts and real session credentials."""

from uuid import uuid4

import pytest
from hypothesis import given
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.tokens import issue_access_token
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import Role, User, WorkspaceMembership
from app.services.access_requests import issue_invite
from app.services.password_reset import issue_password_reset
from app.services.sessions import start_session
from tests.contract_conformance._harness import cases, check_case, operations, registered, settings
from tests.test_auth_session_concurrency import OLD_PASSWORD, _account

pytestmark = pytest.mark.integration
OPERATIONS = operations(tag="auth")


@pytest.fixture
def auth_world(guarded_database, jwt_session_mode, monkeypatch):
    """Seed development context and a read-only demo account in guarded Postgres."""
    engine = create_engine(guarded_database.database_url)
    with Session(engine) as db:
        with monkeypatch.context() as seed_environment:
            seed_environment.setenv("ENV", "development")
            seed_development(db)
        demo = User(email=f"demo-{uuid4().hex}@example.com", display_name="Demo", is_active=True)
        db.add(demo)
        db.flush()
        viewer = db.query(Role).filter(Role.name == "viewer").one()
        db.add(WorkspaceMembership(user_id=demo.id, workspace_id=DEVELOPMENT_SANDBOX_ID,
                                   role_id=viewer.id, is_active=True))
        db.commit()
        monkeypatch.setenv("DEMO_USER_EMAIL", demo.email)
    yield engine
    engine.dispose()


@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
@pytest.mark.parametrize("mode", ["jwt", "disabled"])
def test_auth(operation, mode, auth_world, api_client, monkeypatch):
    """Exercise schema-valid and schema-invalid auth bodies in both supported modes."""
    monkeypatch.setenv("AUTH_MODE", mode)
    monkeypatch.setenv("ENV", "development" if mode == "disabled" else "production")
    client = api_client(raise_server_exceptions=False)
    user_id, email = _account(auth_world)

    def prepare(case, client):
        client.cookies.clear()
        case.cookies = {}
        if mode != "jwt":
            return
        path = operation.path
        if path == "/api/auth/me" or path in {"/api/auth/refresh", "/api/auth/logout"}:
            with Session(auth_world) as db:
                family, token = start_session(db, db.get(User, user_id), request=None)
                access = issue_access_token(user_id, session_id=family.id)
                db.commit()
            case.headers = {**(case.headers or {}), "Authorization": f"Bearer {access}"}
            case.cookies = {"fermplot_refresh": token}
        if path == "/api/auth/login" and isinstance(case.body, dict):
            case.body.update(email=email, password=OLD_PASSWORD)
        if path == "/api/auth/forgot-password" and isinstance(case.body, dict):
            case.body["email"] = email
        if path in {"/api/auth/invite", "/api/auth/accept-invite", "/api/auth/password-reset"}:
            target_id, _ = _account(auth_world)
            with Session(auth_world) as db:
                user = db.get(User, target_id)
                token = (issue_invite(user) if "invite" in path else issue_password_reset(user)).token
            if operation.method == "get":
                case.query = {**(case.query or {}), "token": token}
            elif isinstance(case.body, dict):
                case.body["token"] = token

    @settings
    @given(case=cases(operation, headers={"Authorization": "", "X-API-Key": ""}))
    def valid(case):
        check_case(case, client, prepare=prepare)

    @settings
    @given(case=cases(operation, invalid_body=True,
                      headers={"Authorization": "", "X-API-Key": ""}))
    def invalid(case):
        client.cookies.clear()
        check_case(case, client, invalid_body=True)

    valid()
    if any(body.is_negatable for body in operation.body):
        invalid()
