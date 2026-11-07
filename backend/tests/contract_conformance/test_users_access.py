"""Golden response conformance for accounts, access requests and credentials."""

from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from hypothesis import given
from sqlalchemy.orm import Session

from app.core.authorization import active_workspace
from app.core.emails import normalize_email
from app.models.domain import Run, User
from app.services.access_requests import submit_access_request
from app.services.users import assign_membership
from tests.contract_conformance._harness import (
    authorized_headers, body_is_invalid, cases, check_case, operations, registered, settings,
)
from tests.factories.platform_admins import create_platform_admin

pytestmark = pytest.mark.integration
OPERATIONS = [op for tag in ("users", "access-requests", "api-tokens", "activity")
              for op in operations(tag=tag)]


@pytest.fixture
def access_world(series_study, authed_client, ids, monkeypatch):
    """Seed a persisted administrator and disposable management targets."""
    monkeypatch.setenv("FEATURE_AGENT_ACCESS_ENABLED", "true")
    monkeypatch.setenv("JWT_SECRET", "contract-users-access-signing-secret-at-least-32-characters")
    workspace = active_workspace(series_study.actor)
    with Session(series_study.engine) as db:
        admin = create_platform_admin(db, f"contract-admin-{uuid4()}")
        assign_membership(db, db.get(User, admin.id), workspace_id=workspace.id, role_name="admin")
        db.commit()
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

    return SimpleNamespace(client=client, headers=headers, engine=series_study.engine, identifiers=ids(series_study),
                           admin_id=admin.id,
                           target_user=target_user, target_request=target_request,
                           target_token=target_token)


def _known_missing(case, response, identifiers):
    parameter = next((name for name in ("user_id", "request_id", "token_id")
                      if name in (case.path_parameters or {})), None)
    if parameter is None or case.path_parameters[parameter] != identifiers[parameter][1]:
        return False
    return f"{case.method.upper()} {case.operation.path}" in MISSING_KEYS and response.status_code == 404 and response.json() in (
        {"detail": {"code": "user_not_found"}},
        {"detail": {"code": "access_request_not_found"}},
        {"detail": {"code": "not_found"}},
    )


def _known_parse(case, response):
    return f"{case.method.upper()} {case.operation.path}" in PARSE_KEYS and response.status_code == 400 and response.json() == {
        "detail": "There was an error parsing the body"}


def _known_token_validation(case, response):
    return case.operation.path == "/api/api-tokens" and response.status_code == 422 and response.json() == {
        "detail": {"code": "invalid_credential_request"}}


def _known_user_nul(case, response):
    if (response.status_code != 500 or response.text != "Internal Server Error"
            or response.headers.get("content-type", "").split(";", 1)[0] != "text/plain"
            or not isinstance(case.body, dict)):
        return False
    key = f"{case.method.upper()} {case.operation.path}"
    field = {"POST /api/users": "email", "PATCH /api/users/{user_id}": "display_name",
             "POST /api/api-tokens": "name"}.get(key)
    return field is not None and isinstance(case.body.get(field), str) and "\x00" in case.body[field]


KNOWN = (("server-error", _known_user_nul), ("undeclared-status", _known_user_nul),
         ("undeclared-status", _known_parse),
         ("body-schema", _known_token_validation))


@pytest.mark.conformance_sweep
@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_users_access(operation, access_world):
    """Exercise generated valid, invalid-body and missing-resource requests."""
    client, headers = access_world.client, access_world.headers
    target_user, target_request = access_world.target_user, access_world.target_request
    target_token = access_world.target_token
    series_study_engine = access_world.engine
    identifiers = access_world.identifiers
    if "user_id" in {p.name for p in operation.path_parameters}:
        identifiers["user_id"] = (str(target_user()), str(uuid4()))
    if "request_id" in {p.name for p in operation.path_parameters}:
        identifiers["request_id"] = (str(target_request()), str(uuid4()))
    if "token_id" in {p.name for p in operation.path_parameters}:
        identifiers["token_id"] = (str(target_token()), str(uuid4()))

    missing_run_ids = set()

    def token_missing(case, response):
        return (case.operation.path == "/api/api-tokens" and case.method.upper() == "POST"
                and response.status_code == 404 and response.json() == {"detail": {"code": "not_found"}}
                and isinstance(case.body, dict) and case.body.get("resource_mode") == "runs"
                and bool(set(map(str, case.body.get("run_ids", []))) & missing_run_ids))

    def duplicate_email(case, response):
        if (case.method.upper() != "POST" or case.operation.path != "/api/users"
                or not isinstance(case.body, dict) or not isinstance(case.body.get("email"), str)
                or response.status_code != 409 or response.json() != {"detail": {"code": "email_already_exists"}}):
            return False
        with Session(series_study_engine) as db:
            return db.query(User.id).filter(User.email == normalize_email(case.body["email"])).first() is not None

    known = (*KNOWN, ("undeclared-status", token_missing), ("undeclared-status", duplicate_email))

    def prepare(case, client):
        missing_run_ids.clear()
        if (case.operation.path == "/api/api-tokens" and case.method.upper() == "POST"
                and not body_is_invalid(case) and isinstance(case.body, dict)
                and case.body.get("resource_mode") == "runs"):
            requested = {UUID(str(value)) for value in case.body.get("run_ids", [])}
            with Session(series_study_engine) as db:
                existing = {row.id for row in db.query(Run).filter(Run.id.in_(requested))}
            missing_run_ids.update(map(str, requested - existing))
        case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}
        if "user_id" in (case.path_parameters or {}):
            case.path_parameters["user_id"] = str(target_user())
        if "request_id" in (case.path_parameters or {}):
            case.path_parameters["request_id"] = str(target_request())
        if "token_id" in (case.path_parameters or {}):
            case.path_parameters["token_id"] = str(target_token())
            if "user_id" in case.path_parameters:
                case.path_parameters["user_id"] = str(access_world.admin_id)

    @settings
    @given(case=cases(operation, identifiers, headers=headers))
    def valid(case):
        check_case(case, client, prepare=prepare, known=known)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        check_case(case, client, known=(*KNOWN, (
            "undeclared-status", lambda candidate, response: _known_missing(candidate, response, identifiers)
        )))

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(case, client, invalid_body=True, prepare=prepare, known=known)

    valid()
    if operation.path_parameters:
        missing()
    if any(body.is_negatable for body in operation.body):
        invalid()


MISSING_KEYS = (
    "PATCH /api/users/{user_id}",
    "POST /api/users/{user_id}/invite",
    "POST /api/users/{user_id}/memberships",
    "DELETE /api/users/{user_id}/memberships/{workspace_id}",
    "POST /api/access-requests/{request_id}/approve",
    "POST /api/access-requests/{request_id}/decline",
    "POST /api/api-tokens/{token_id}/revoke",
)
PARSE_KEYS = ("POST /api/users", "PATCH /api/users/{user_id}",
              "POST /api/users/{user_id}/memberships", "POST /api/access-requests/{request_id}/approve",
              "POST /api/api-tokens")


@pytest.mark.parametrize("key", [
    pytest.param(key, marks=pytest.mark.xfail(
        strict=True, reason=f"#{1662 if index < 4 else 1663 if index < 6 else 1664} "
        "contract-conformance undeclared-status: missing resource"))
    for index, key in enumerate(MISSING_KEYS)
])
def test_pin_missing_resource(key, access_world):
    """Pin the undocumented missing-resource response for each handler."""
    operation = next(op for op in OPERATIONS if f"{op.method.upper()} {op.path}" == key)
    paths = {p.name: str(uuid4()) for p in operation.path_parameters}
    body = {"display_name": "Changed"} if operation.method.upper() == "PATCH" else None
    if key.endswith("/memberships"):
        body = {"workspace_id": access_world.identifiers["workspace_id"][0], "role": "viewer"}
    kwargs = {"path_parameters": paths, "headers": access_world.headers}
    if body is not None:
        kwargs.update(body=body, media_type="application/json")
    check_case(operation.Case(**kwargs), access_world.client)


@pytest.mark.xfail(strict=True, reason="#1561 contract-conformance undeclared-status: malformed JSON")
@pytest.mark.parametrize("key", PARSE_KEYS)
def test_pin_malformed_json(key, access_world):
    """Pin the undocumented parser response on request-body handlers."""
    operation = next(op for op in OPERATIONS if f"{op.method.upper()} {op.path}" == key)
    paths = {p.name: str(access_world.target_request() if p.name == "request_id" else
                          access_world.target_user()) for p in operation.path_parameters}
    check_case(operation.Case(path_parameters=paths, headers=access_world.headers,
                              body=(b"\x80" if key == "POST /api/api-tokens" else
                                    b"\xe3\xb1\xa4\x94\x80" if key.endswith("/memberships") else
                                    b"\xa0\xa5\x0b\x01\x10\x1c\xf7\x7d\x0a\x76"), media_type="application/json"), access_world.client,
               invalid_body=True)


@pytest.mark.xfail(strict=True, reason="#1606 contract-conformance body-schema: token validation envelope")
def test_pin_token_validation(access_world):
    """Pin the token route's response envelope for a schema-invalid body."""
    operation = next(op for op in OPERATIONS if op.path == "/api/api-tokens" and op.method.upper() == "POST")
    check_case(operation.Case(headers={**access_world.headers, "Idempotency-Key": str(uuid4())},
                              body={}, media_type="application/json"), access_world.client,
               invalid_body=True)


@pytest.mark.xfail(strict=True, reason="#1665 contract-conformance undeclared-status: absent fixed run")
def test_pin_token_missing_run(access_world):
    """Pin the undocumented response for a requested run absent from the database."""
    operation = next(op for op in OPERATIONS if op.path == "/api/api-tokens" and op.method.upper() == "POST")
    check_case(operation.Case(headers={**access_world.headers, "Idempotency-Key": str(uuid4())},
                              body={"name": "0", "resource_mode": "runs", "role_ceiling": "viewer",
                                    "scopes": ["data:read"], "run_ids": [str(uuid4())]},
                              media_type="application/json"), access_world.client)


@pytest.mark.xfail(strict=True, reason="contract-conformance server-error: NUL email; #1688")
def test_pin_create_user_nul_email(access_world):
    """Pin a schema-valid email containing NUL reaching the database lookup."""
    operation = next(op for op in OPERATIONS if op.path == "/api/users" and op.method.upper() == "POST")
    check_case(operation.Case(headers=access_world.headers, body={
        "display_name": "0", "email": "0@\x00", "password": "PublicContractPassword-123!"},
        media_type="application/json"), access_world.client)


@pytest.mark.xfail(strict=True, reason="contract-conformance server-error: NUL display name; #1689")
def test_pin_update_user_nul_display_name(access_world):
    """Pin a schema-valid display name containing NUL reaching the database write."""
    operation = next(op for op in OPERATIONS if op.path == "/api/users/{user_id}" and op.method.upper() == "PATCH")
    check_case(operation.Case(headers=access_world.headers,
                              path_parameters={"user_id": str(access_world.target_user())},
                              body={"display_name": "\x00"}, media_type="application/json"), access_world.client)


@pytest.mark.xfail(strict=True, reason="#1697 contract-conformance undeclared-status: duplicate email")
def test_pin_duplicate_email(access_world):
    """Pin the undocumented conflict for an account email already stored in the database."""
    user_id = access_world.target_user()
    with Session(access_world.engine) as db:
        email = db.get(User, user_id).email
    operation = next(op for op in OPERATIONS if op.path == "/api/users" and op.method.upper() == "POST")
    check_case(operation.Case(headers=access_world.headers, body={
        "display_name": "0", "email": email, "password": "PublicContractPassword-123!"},
        media_type="application/json"), access_world.client)


@pytest.mark.xfail(strict=True, reason="contract-conformance server-error: NUL credential name; #1718")
def test_pin_token_nul_name(access_world):
    """Pin a schema-valid credential name containing NUL reaching the database write."""
    operation = next(op for op in OPERATIONS if op.path == "/api/api-tokens" and op.method.upper() == "POST")
    check_case(operation.Case(headers={**access_world.headers, "Idempotency-Key": str(uuid4())},
                              body={"name": "\x00", "resource_mode": "workspace", "role_ceiling": "viewer",
                                    "scopes": ["data:read"]}, media_type="application/json"), access_world.client)
