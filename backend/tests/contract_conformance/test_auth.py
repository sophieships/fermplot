"""Golden auth requests through persisted accounts and real session credentials."""

import json
import os
from collections import Counter
from uuid import UUID, uuid4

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
from tests.contract_conformance._harness import (
    EXECUTED, ROOT, RUN_ID, cases, check_case, operations, registered, settings,
)
from tests.test_auth_session_concurrency import OLD_PASSWORD, _account

pytestmark = pytest.mark.integration
OPERATIONS = operations(tag="auth")
MODE_COUNTS = Counter()
SESSION_PATHS = {
    "/api/auth/accept-invite", "/api/auth/demo", "/api/auth/forgot-password",
    "/api/auth/invite", "/api/auth/login", "/api/auth/password-reset", "/api/auth/refresh",
}
BODY_OPERATIONS = [op for op in OPERATIONS if op.body]
SESSION_OPERATIONS = [op for op in OPERATIONS if op.path in SESSION_PATHS
                      and not (op.path == "/api/auth/demo" and op.method == "get")]


def _detail(response, status, detail):
    return (response.status_code == status
            and "application/json" in response.headers.get("content-type", "")
            and response.json().get("detail") == detail)


def _malformed_json(case, response):
    if case.operation not in BODY_OPERATIONS or not isinstance(case.body, bytes):
        return False
    try:
        json.loads(case.body)
    except (ValueError, UnicodeDecodeError):
        return _detail(response, 400, "There was an error parsing the body")
    return False


def _workspace_error(case, response):
    if case.operation.path != "/api/auth/me":
        return False
    raw = next((value for key, value in (case.headers or {}).items()
                if key.lower() == "x-workspace-id"), None)
    if raw is None:
        return False
    try:
        UUID(raw)
    except ValueError:
        return _detail(response, 422, {"code": "invalid_workspace_id"})
    return False


def _password_policy(case, response):
    return (case.operation.path in {"/api/auth/accept-invite", "/api/auth/password-reset"}
            and isinstance(case.body, dict) and isinstance(case.body.get("password"), str)
            and len(case.body["password"]) < 12
            and _detail(response, 422, {"code": "password_policy",
                                       "message": "Password must be at least 12 characters"}))


def _known(mode):
    def disabled_session(case, response):
        return (mode == "disabled" and case.operation in SESSION_OPERATIONS
                and _detail(response, 503, {"code": "session_login_unavailable"}))
    return (("undeclared-status", _malformed_json), ("body-schema", _workspace_error),
            ("body-schema", _password_policy), ("server-error", disabled_session),
            ("undeclared-status", disabled_session))


def _session_context(engine, user_id):
    with Session(engine) as db:
        family, token = start_session(db, db.get(User, user_id), request=None)
        access = issue_access_token(user_id, session_id=family.id)
        db.commit()
    return {"Authorization": f"Bearer {access}"}, {"fermplot_refresh": token}


def _recovery_token(engine, path):
    target_id, _ = _account(engine)
    with Session(engine) as db:
        user = db.get(User, target_id)
        return (issue_invite(user) if "invite" in path else issue_password_reset(user)).token


@pytest.fixture(autouse=True)
def record_auth_mode_counts(request):
    """Persist measured JWT and disabled request totals alongside harness counters."""
    mode = request.node.callspec.params.get("mode", "disabled" if
                                           request.node.originalname == "test_pin_disabled_session" else "jwt")
    before = sum(EXECUTED.values())
    yield
    MODE_COUNTS[mode] += sum(EXECUTED.values()) - before
    worker = os.environ.get("PYTEST_XDIST_WORKER", "main")
    directory = ROOT / "backend/.contract-conformance"
    directory.mkdir(exist_ok=True)
    (directory / f"auth-modes-{RUN_ID}-{worker}.json").write_text(
        json.dumps(dict(MODE_COUNTS), indent=2) + "\n"
    )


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
            headers, case.cookies = _session_context(auth_world, user_id)
            case.headers = {**(case.headers or {}), **headers}
        if path == "/api/auth/login" and isinstance(case.body, dict):
            case.body.update(email=email, password=OLD_PASSWORD)
        if path == "/api/auth/forgot-password" and isinstance(case.body, dict):
            case.body["email"] = email
        if path in {"/api/auth/invite", "/api/auth/accept-invite", "/api/auth/password-reset"}:
            token = _recovery_token(auth_world, path)
            if operation.method == "get":
                case.query = {**(case.query or {}), "token": token}
            elif isinstance(case.body, dict):
                case.body["token"] = token

    @settings
    @given(case=cases(operation, headers={"Authorization": "", "X-API-Key": ""}))
    def valid(case):
        check_case(case, client, prepare=prepare, known=_known(mode))

    @settings
    @given(case=cases(operation, invalid_body=True,
                      headers={"Authorization": "", "X-API-Key": ""}))
    def invalid(case):
        client.cookies.clear()
        check_case(case, client, invalid_body=True, known=_known(mode))

    valid()
    if any(body.is_negatable for body in operation.body):
        invalid()


@pytest.mark.xfail(strict=True, reason="#1561: malformed JSON returns undeclared 400")
@pytest.mark.parametrize("operation", [registered(op) for op in BODY_OPERATIONS])
@pytest.mark.parametrize("mode", ["jwt", "disabled"])
def test_pin_malformed_json(operation, mode, auth_world, api_client, monkeypatch):
    """Malformed JSON reaches the shared parser's undeclared 400 response."""
    monkeypatch.setenv("AUTH_MODE", mode)
    monkeypatch.setenv("ENV", "development" if mode == "disabled" else "production")
    case = operation.Case(body=b"\x80", media_type="application/json")
    check_case(case, api_client(raise_server_exceptions=False), invalid_body=True)


@pytest.mark.xfail(strict=True, reason="#1562: disabled session endpoint returns undeclared 503")
@pytest.mark.parametrize("operation", [registered(op) for op in SESSION_OPERATIONS])
def test_pin_disabled_session(operation, auth_world, api_client, monkeypatch):
    """Disabled mode returns an undeclared service error for session endpoints."""
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("ENV", "development")
    bodies = {
        "/api/auth/login": {"email": "person@example.com", "password": "0"},
        "/api/auth/forgot-password": {"email": "person@example.com"},
        "/api/auth/accept-invite": {"token": "0", "password": "0"},
        "/api/auth/password-reset": {"token": "0", "password": "0"},
    }
    kwargs = {}
    if operation.body:
        kwargs.update(body=bodies[operation.path], media_type="application/json")
    if operation.method == "get":
        kwargs["query"] = {"token": "0"}
    check_case(operation.Case(**kwargs), api_client(raise_server_exceptions=False))


@pytest.mark.xfail(strict=True, reason="#1563: password policy detail is an object")
@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS
                                      if op.method == "post" and op.path in {
                                          "/api/auth/accept-invite", "/api/auth/password-reset"}])
def test_pin_password_policy(operation, auth_world, api_client):
    """A valid recovery token and short password produce an incompatible 422 body."""
    case = operation.Case(body={"password": "0", "token": _recovery_token(auth_world, operation.path)},
                          media_type="application/json")
    check_case(case, api_client(raise_server_exceptions=False))


@pytest.mark.xfail(strict=True, reason="#1555: malformed workspace selector detail is an object")
@pytest.mark.parametrize("mode", ["jwt", "disabled"])
def test_pin_workspace_selector(mode, auth_world, api_client, monkeypatch):
    """An authenticated me request with an invalid selector has an incompatible 422 body."""
    monkeypatch.setenv("AUTH_MODE", mode)
    monkeypatch.setenv("ENV", "development" if mode == "disabled" else "production")
    user_id, _ = _account(auth_world)
    headers, cookies = _session_context(auth_world, user_id)
    headers["X-Workspace-ID"] = "null"
    operation = next(op for op in OPERATIONS if op.path == "/api/auth/me")
    check_case(operation.Case(headers=headers, cookies=cookies),
               api_client(raise_server_exceptions=False))
