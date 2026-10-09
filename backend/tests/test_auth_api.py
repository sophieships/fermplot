"""Tests for auth principal resolution and the auth API."""

import hashlib
import re
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock
from uuid import uuid4

import jwt
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError
from starlette.requests import Request

from app.core.auth import (
    DEV_PRINCIPAL_ID,
    INVALID_SESSION_TOKEN_DETAIL,
    JWT_ACCESS_COOKIE,
    MISSING_SESSION_TOKEN_DETAIL,
    PRINCIPAL_DEACTIVATED_DETAIL,
    require_auth,
    _resolve_service_principal,
)
from app.core.passwords import PasswordPolicyError, verify_password
from app.core.rate_limit import LOGIN_LIMIT, limiter
from app.core.tokens import (
    TokenType,
    access_ttl,
    decode_token,
    issue_access_token,
    issue_refresh_token,
    refresh_ttl,
)
from app.api.endpoints.auth import JWT_REFRESH_COOKIE
from app.services.sessions import ROTATION_GRACE
from tests.identity_doubles import FakeIdentityDB, ROLE_IDS
from tests.password_fixtures import suite_password_hash
from app.db.database import get_db
from app.db.seeds.workspaces import PERSONAS_BY_KEY
from app.main import app
from app.models.domain import ServicePrincipal, User, UserRole, UserSession, Workspace, WorkspaceMembership

pytestmark = pytest.mark.core


def _make_request(
    method: str = "GET",
    path: str = "/api/auth/me",
    cookies: dict[str, str] | None = None,
) -> Request:
    headers = []
    if cookies:
        cookie_header = "; ".join(f"{name}={value}" for name, value in cookies.items())
        headers.append((b"cookie", cookie_header.encode()))
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "headers": headers,
        "query_string": b"",
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
        "scheme": "http",
    }
    return Request(scope)


def _make_db(
    service_principal: ServicePrincipal | None = None,
    roles: list[str] | None = None,
) -> MagicMock:
    db = MagicMock()
    principal_query = MagicMock()
    principal_query.filter.return_value.first.return_value = service_principal

    if service_principal is None:
        db.query.return_value = principal_query
        return db

    role_query = MagicMock()
    role_query.join.return_value.filter.return_value.order_by.return_value.all.return_value = [
        (role_name,) for role_name in (roles or [])
    ]
    workspace_query = MagicMock()
    workspace_result = (
        workspace_query.join.return_value.join.return_value.filter.return_value.order_by.return_value
    )
    workspace_result.all.return_value = []
    db.query.side_effect = [principal_query, role_query, workspace_query]
    return db


@pytest.fixture
def auth_client(api_client, monkeypatch):
    monkeypatch.setattr("app.api.endpoints.auth.workspace_has_stale_catalogue", lambda *_: False)
    return api_client()


@pytest.mark.parametrize(
    ("x_api_key", "authorization"),
    [
        pytest.param("service-key", None, id="x-api-key-header"),
        pytest.param(None, "Bearer service-key", id="bearer-header"),
    ],
)
def test_require_auth_returns_service_principal(
    monkeypatch: pytest.MonkeyPatch,
    x_api_key: str | None,
    authorization: str | None,
):
    api_key_hash = hashlib.sha256(b"service-key").hexdigest()
    service_principal = ServicePrincipal(
        id=uuid4(),
        name="Automation Worker",
        api_key_hash=api_key_hash,
        is_active=True,
    )

    monkeypatch.setenv("AUTH_MODE", "api_key")
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("API_KEY_HASH", api_key_hash)

    principal = require_auth(
        request=_make_request(),
        x_api_key=x_api_key,
        authorization=authorization,
        db=_make_db(service_principal=service_principal, roles=["admin", "viewer"]),
    )

    assert principal.id == service_principal.id
    assert principal.display_name == "Automation Worker"
    assert principal.principal_type == "service"
    assert principal.roles == ["admin", "viewer"]
    assert principal.credential_type == "api_key"
    assert principal.api_key_hash == api_key_hash
    assert "api_key_hash" not in principal.model_dump()


def test_require_auth_returns_synthetic_principal_without_record(
    monkeypatch: pytest.MonkeyPatch,
):
    api_key = "legacy-key"
    api_key_hash = hashlib.sha256(api_key.encode()).hexdigest()

    monkeypatch.setenv("AUTH_MODE", "api_key")
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("API_KEY_HASH", api_key_hash)

    principal = require_auth(
        request=_make_request(),
        x_api_key=api_key,
        authorization=None,
        db=_make_db(),
    )

    assert principal.display_name == f"api_key:{api_key_hash[:12]}"
    assert principal.principal_type == "service"
    assert principal.roles == []


def test_require_auth_returns_503_on_principal_lookup_db_error(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
):
    api_key = "legacy-key"
    api_key_hash = hashlib.sha256(api_key.encode()).hexdigest()
    db = MagicMock()
    principal_query = MagicMock()
    principal_query.filter.side_effect = SQLAlchemyError("db hiccup")
    db.query.return_value = principal_query

    monkeypatch.setenv("AUTH_MODE", "api_key")
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("API_KEY_HASH", api_key_hash)

    with caplog.at_level("ERROR"), pytest.raises(HTTPException) as exc_info:
        require_auth(
            request=_make_request(),
            x_api_key=api_key,
            authorization=None,
            db=db,
        )

    assert exc_info.value.status_code == 503
    assert exc_info.value.detail == "Authentication service temporarily unavailable"
    assert "Failed to resolve service principal" in caplog.text


def test_resolve_service_principal_returns_503_on_role_lookup_db_error(
    caplog: pytest.LogCaptureFixture,
):
    api_key_hash = hashlib.sha256(b"service-key").hexdigest()
    service_principal = ServicePrincipal(
        id=uuid4(),
        name="Automation Worker",
        api_key_hash=api_key_hash,
        is_active=True,
    )
    principal_query = MagicMock()
    principal_query.filter.return_value.first.return_value = service_principal
    role_query = MagicMock()
    role_query.join.return_value.filter.return_value.order_by.return_value.all.side_effect = (
        SQLAlchemyError("role query failed")
    )
    db = MagicMock()
    db.query.side_effect = [principal_query, role_query]

    with caplog.at_level("ERROR"), pytest.raises(HTTPException) as exc_info:
        _resolve_service_principal(db, api_key_hash)

    assert exc_info.value.status_code == 503
    assert exc_info.value.detail == "Authentication service temporarily unavailable"
    assert "Failed to resolve roles for service principal" in caplog.text


@pytest.mark.parametrize(
    ("x_api_key", "detail"),
    [
        pytest.param("wrong-key", "Invalid API key", id="wrong-key"),
        pytest.param(None, "Missing API key", id="no-key"),
    ],
)
def test_require_auth_rejects_an_unusable_api_key(
    monkeypatch: pytest.MonkeyPatch,
    x_api_key: str | None,
    detail: str,
):
    monkeypatch.setenv("AUTH_MODE", "api_key")
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("API_KEY_HASH", hashlib.sha256(b"correct-key").hexdigest())

    with pytest.raises(HTTPException) as exc_info:
        require_auth(
            request=_make_request(),
            x_api_key=x_api_key,
            authorization=None,
            db=MagicMock(),
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == detail


def test_require_auth_rejects_inactive_service_principal(
    monkeypatch: pytest.MonkeyPatch,
):
    api_key = "service-key"
    api_key_hash = hashlib.sha256(api_key.encode()).hexdigest()
    inactive_principal = ServicePrincipal(
        id=uuid4(),
        name="Disabled Worker",
        api_key_hash=api_key_hash,
        is_active=False,
    )

    monkeypatch.setenv("AUTH_MODE", "api_key")
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("API_KEY_HASH", api_key_hash)

    with pytest.raises(HTTPException) as exc_info:
        require_auth(
            request=_make_request(),
            x_api_key=api_key,
            authorization=None,
            db=_make_db(service_principal=inactive_principal),
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == "Principal deactivated"


def test_get_auth_me_returns_resolved_principal(
    auth_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    api_key = "service-key"
    api_key_hash = hashlib.sha256(api_key.encode()).hexdigest()
    service_principal = ServicePrincipal(
        id=uuid4(),
        name="Automation Worker",
        api_key_hash=api_key_hash,
        is_active=True,
    )

    monkeypatch.setenv("AUTH_MODE", "api_key")
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("API_KEY_HASH", api_key_hash)
    app.dependency_overrides[get_db] = lambda: _make_db(
        service_principal=service_principal,
        roles=["admin"],
    )

    response = auth_client.get("/api/auth/me", headers={"X-API-Key": api_key})

    assert response.status_code == 200
    assert response.json() == {
        "id": str(service_principal.id),
        "display_name": "Automation Worker",
        "principal_type": "service",
        "roles": ["admin"],
        "email": None,
        "platform_roles": ["admin"],
        "workspaces": [],
        "active_workspace": None,
        "context_required": False,
        "catalogue_stale": False,
        "demo": False,
        "example_workspace_id": None,
    }


def test_get_auth_me_returns_dev_principal_when_disabled(
    auth_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("ENV", "development")
    monkeypatch.delenv("WORKSPACE_ENFORCEMENT_ENABLED", raising=False)
    app.dependency_overrides[get_db] = lambda: MagicMock()

    response = auth_client.get("/api/auth/me")

    assert response.status_code == 200
    assert response.json() == {
        "id": str(DEV_PRINCIPAL_ID),
        "display_name": "dev",
        "principal_type": "service",
        "roles": ["admin"],
        "email": None,
        "platform_roles": ["admin"],
        "workspaces": [],
        "active_workspace": None,
        "context_required": False,
        "catalogue_stale": False,
        "demo": False,
        "example_workspace_id": None,
    }


def test_get_auth_me_requires_auth(
    auth_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("AUTH_MODE", "api_key")
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("API_KEY_HASH", hashlib.sha256(b"correct-key").hexdigest())
    app.dependency_overrides[get_db] = lambda: MagicMock()

    response = auth_client.get("/api/auth/me")

    assert response.status_code == 401
    assert response.json()["detail"] == "Missing API key"


JWT_TEST_SECRET = "session-token-secret-of-sufficient-length"


@pytest.fixture
def jwt_mode(monkeypatch: pytest.MonkeyPatch):
    """Configure JWT authentication with a usable signing secret."""
    monkeypatch.setenv("AUTH_MODE", "jwt")
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("JWT_SECRET", JWT_TEST_SECRET)


def _make_user(is_active: bool = True) -> User:
    return User(
        id=uuid4(),
        email="scientist@example.com",
        display_name="Dr. Ada Scientist",
        is_active=is_active,
    )


def _session_for(user_id, *, revoked_reason: str | None = None) -> UserSession:
    """Build a live (or revoked) session family for ``user_id``."""
    return UserSession(
        id=uuid4(),
        user_id=user_id,
        current_token_id=uuid4().hex,
        created_at=datetime.now(UTC),
        last_rotated_at=datetime.now(UTC),
        revoked_at=datetime.now(UTC) if revoked_reason else None,
        revoked_reason=revoked_reason,
    )


def _current_refresh_token(session: UserSession, *, ttl: timedelta | None = None) -> str:
    """Mint the refresh token the family currently honours."""
    return issue_refresh_token(
        session.user_id, session_id=session.id, token_id=session.current_token_id, ttl=ttl
    )


@pytest.mark.parametrize("source", ["cookie", "bearer", "both"])
def test_require_auth_resolves_the_session_credential(jwt_mode, source):
    user = _make_user()
    session_id = uuid4()
    token = issue_access_token(user.id, session_id=session_id)
    principal = require_auth(
        request=_make_request(cookies={JWT_ACCESS_COOKIE: token} if source != "bearer" else {}),
        x_api_key=None,
        authorization=None if source == "cookie" else f"Bearer {issue_access_token(uuid4()) if source == 'both' else token}",
        db=_credentials_db(user, roles=["scientist"]),
    )
    assert principal.id == user.id
    assert principal.principal_type == "user"
    assert principal.email == user.email
    assert principal.roles == ["scientist"]
    assert principal.registered is True
    assert principal.credential_type == "session"
    assert principal.session_id == session_id
    assert principal.credential_expires_at > datetime.now(UTC)
    assert {"credential_expires_at", "session_id", "credential_type"}.isdisjoint(principal.model_dump())


@pytest.mark.parametrize(
    ("make_token", "detail"),
    [
        pytest.param(None, MISSING_SESSION_TOKEN_DETAIL, id="no-token"),
        pytest.param(
            lambda: issue_access_token(uuid4(), ttl=timedelta(seconds=-1)),
            INVALID_SESSION_TOKEN_DETAIL,
            id="expired-access-token",
        ),
        pytest.param(
            lambda: issue_refresh_token(uuid4(), session_id=uuid4()),
            INVALID_SESSION_TOKEN_DETAIL,
            id="refresh-token-as-access-token",
        ),
    ],
)
def test_require_auth_rejects_an_unusable_session_token(jwt_mode, make_token, detail: str):
    cookies = {JWT_ACCESS_COOKIE: make_token()} if make_token else None

    with pytest.raises(HTTPException) as exc_info:
        require_auth(
            request=_make_request(cookies=cookies),
            x_api_key=None,
            authorization=None,
            db=MagicMock(),
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == detail
    assert exc_info.value.headers == {"WWW-Authenticate": "Bearer"}


def test_require_auth_rejects_a_token_for_an_unknown_user(jwt_mode):
    with pytest.raises(HTTPException) as exc_info:
        require_auth(
            request=_make_request(cookies={JWT_ACCESS_COOKIE: issue_access_token(uuid4())}),
            x_api_key=None,
            authorization=None,
            db=_credentials_db(None),
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == INVALID_SESSION_TOKEN_DETAIL


def test_require_auth_rejects_a_deactivated_user(jwt_mode):
    user = _make_user(is_active=False)

    with pytest.raises(HTTPException) as exc_info:
        require_auth(
            request=_make_request(cookies={JWT_ACCESS_COOKIE: issue_access_token(user.id)}),
            x_api_key=None,
            authorization=None,
            db=_credentials_db(user),
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == PRINCIPAL_DEACTIVATED_DETAIL
    assert exc_info.value.headers == {"WWW-Authenticate": "Bearer"}


def test_require_auth_reports_an_unreadable_identity_store(jwt_mode):
    db = MagicMock()
    db.query.side_effect = SQLAlchemyError("connection lost")

    with pytest.raises(HTTPException) as exc_info:
        require_auth(
            request=_make_request(cookies={JWT_ACCESS_COOKIE: issue_access_token(uuid4())}),
            x_api_key=None,
            authorization=None,
            db=db,
        )

    assert exc_info.value.status_code == 503


def test_require_auth_rejects_an_unsigned_token(jwt_mode):
    user = _make_user()
    unsigned = jwt.encode(
        {
            "sub": str(user.id),
            "typ": "access",
            "iat": datetime.now(UTC),
            "exp": datetime.now(UTC) + timedelta(minutes=5),
            "jti": "unsigned",
        },
        key="",
        algorithm="none",
    )

    with pytest.raises(HTTPException) as exc_info:
        require_auth(
            request=_make_request(cookies={JWT_ACCESS_COOKIE: unsigned}),
            x_api_key=None,
            authorization=None,
            db=_credentials_db(user),
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == INVALID_SESSION_TOKEN_DETAIL


LOGIN_PASSWORD = "correct-horse-battery-staple"


@pytest.fixture(autouse=True)
def _rate_limiter_disabled():
    """Keep this module's sign-in calls off the shared per-IP login budget."""
    previous = limiter.enabled
    limiter.enabled = False
    yield
    limiter.enabled = previous


def _credentials_db(user, roles=None, workspaces=None, sessions=None):
    role_rows = [UserRole(user_id=user.id, role_id=ROLE_IDS[role]) for role in roles or []]
    access = list(workspaces or [])
    identity = FakeIdentityDB(
        users=[user] if user is not None else [], user_roles=role_rows,
        workspaces=[workspace for workspace, _ in access],
        memberships=[WorkspaceMembership(
            workspace_id=workspace.id, user_id=user.id, role_id=ROLE_IDS[role], is_active=True
        ) for workspace, role in access],
    )
    identity.tables[UserSession] = list(sessions or [])
    return MagicMock(wraps=identity)


def _workspace_access(slug: str = "lab", role: str = "scientist"):
    """One (workspace, role) row as the membership join returns it."""
    return (Workspace(id=uuid4(), slug=slug, name=slug.title(), status="active"), role)


def _make_credentialed_user(is_active: bool = True) -> User:
    return User(
        id=uuid4(),
        email="scientist@example.com",
        display_name="Dr. Ada Scientist",
        password_hash=suite_password_hash(LOGIN_PASSWORD),
        is_active=is_active,
    )


def _set_cookie_names(response) -> set[str]:
    """Return the names of the cookies this response sets."""
    return {header.split("=", 1)[0] for header in response.headers.get_list("set-cookie")}


def _cookie_value(response, name: str) -> str:
    """Return the value this response sets for one cookie."""
    for header in response.headers.get_list("set-cookie"):
        if header.split("=", 1)[0] == name:
            return header.split("=", 1)[1].split(";", 1)[0]
    raise AssertionError(f"Response set no {name} cookie")


def _cookie_attributes(response, name: str) -> dict[str, str]:
    """Return one Set-Cookie header's attributes keyed by lower-cased name, values verbatim."""
    for header in response.headers.get_list("set-cookie"):
        if header.split("=", 1)[0] != name:
            continue
        attributes: dict[str, str] = {}
        for part in header.split(";")[1:]:
            key, _, value = part.strip().partition("=")
            attributes[key.lower()] = value
        return attributes
    raise AssertionError(f"Response set no {name} cookie")


@pytest.mark.parametrize("environment,secure", [("production", True), ("development", False)])
def test_login_issues_a_scoped_session(auth_client, jwt_mode, monkeypatch, environment, secure):
    monkeypatch.setenv("ENV", environment)
    user = _make_credentialed_user()
    db = _credentials_db(user, roles=["scientist"], workspaces=[_workspace_access()])
    app.dependency_overrides[get_db] = lambda: db
    response = auth_client.post(
        "/api/auth/login",
        json={"email": "  Scientist@Example.COM ", "password": LOGIN_PASSWORD},
        headers={"User-Agent": "suite/1.0", "X-Real-IP": "203.0.113.9"},
    )
    assert response.status_code == 200
    body = response.json()
    assert (body["id"], body["principal_type"], body["roles"]) == (
        str(user.id), "user", ["scientist"]
    )
    assert "password_hash" not in body
    assert [entry["slug"] for entry in body["workspaces"]] == ["lab"]
    assert body["active_workspace"]["slug"] == "lab"
    for cookie, path in ((JWT_ACCESS_COOKIE, "/"), (JWT_REFRESH_COOKIE, "/api/auth")):
        attributes = _cookie_attributes(response, cookie)
        assert "httponly" in attributes
        assert ("secure" in attributes) is secure
        assert attributes["samesite"].lower() == "lax"
        assert attributes["path"] == path
        assert attributes["max-age"] == str(int(refresh_ttl().total_seconds()))
    [session] = [call.args[0] for call in db.add.call_args_list
                 if isinstance(call.args[0], UserSession)]
    access = decode_token(_cookie_value(response, JWT_ACCESS_COOKIE), TokenType.ACCESS)
    refresh = decode_token(_cookie_value(response, JWT_REFRESH_COOKIE), TokenType.REFRESH)
    assert access.subject == refresh.subject == session.user_id == user.id
    assert access.session_id == refresh.session_id == session.id
    assert refresh.token_id == session.current_token_id
    assert access.expires_at - access.issued_at <= access_ttl()
    assert (session.user_agent, session.ip_address, session.revoked_at) == (
        "suite/1.0", "203.0.113.9", None
    )
    db.commit.assert_called_once()


@pytest.mark.parametrize("state", ["wrong-password", "unknown-email", "inactive", "passwordless", "token-password"])
def test_login_refuses_unusable_credentials_without_cookies(auth_client, jwt_mode, state):
    user = _make_credentialed_user(is_active=state != "inactive")
    if state == "passwordless":
        user.password_hash = None
    password = {
        "wrong-password": "not-the-right-password",
        "passwordless": "dummy-password-for-constant-work",
        "token-password": issue_refresh_token(user.id, session_id=uuid4()),
    }.get(state, LOGIN_PASSWORD)
    app.dependency_overrides[get_db] = lambda: _credentials_db(user)
    response = auth_client.post(
        "/api/auth/login",
        json={"email": "nobody@example.com" if state == "unknown-email" else user.email,
              "password": password},
    )
    assert response.status_code == 401
    assert response.json() == {"detail": {"code": "invalid_credentials"}}
    assert _set_cookie_names(response) == set()


def test_login_upgrades_a_hash_made_with_superseded_parameters(
    auth_client: TestClient,
    jwt_mode,
    monkeypatch: pytest.MonkeyPatch,
):
    user = _make_credentialed_user()
    db = _credentials_db(user)
    app.dependency_overrides[get_db] = lambda: db
    monkeypatch.setattr("app.api.endpoints.auth.needs_rehash", lambda stored: True)

    response = auth_client.post(
        "/api/auth/login",
        json={"email": user.email, "password": LOGIN_PASSWORD},
    )

    assert response.status_code == 200
    assert user.password_hash != suite_password_hash(LOGIN_PASSWORD)
    assert verify_password(LOGIN_PASSWORD, user.password_hash)
    assert db.commit.call_count == 1


@pytest.mark.parametrize("rehash", [False, True])
def test_login_refuses_an_unwritable_session_transaction(auth_client, jwt_mode, monkeypatch, rehash):
    user = _make_credentialed_user()
    db = _credentials_db(user)
    db.commit.side_effect = SQLAlchemyError("write failed")
    app.dependency_overrides[get_db] = lambda: db
    monkeypatch.setattr("app.api.endpoints.auth.needs_rehash", lambda stored: rehash)
    response = auth_client.post("/api/auth/login", json={"email": user.email, "password": LOGIN_PASSWORD})
    assert response.status_code == 503
    assert JWT_REFRESH_COOKIE not in response.cookies
    db.rollback.assert_called_once()


@pytest.mark.parametrize("path", ["login", "refresh"])
def test_session_endpoints_report_an_unreadable_identity_store(auth_client, jwt_mode, path):
    db = MagicMock()
    db.query.side_effect = SQLAlchemyError("connection lost")
    app.dependency_overrides[get_db] = lambda: db
    response = auth_client.post(
        f"/api/auth/{path}",
        json={"email": "scientist@example.com", "password": LOGIN_PASSWORD},
        headers=_refresh_cookie(issue_refresh_token(uuid4(), session_id=uuid4())),
    )
    assert response.status_code == 503


def test_login_is_unavailable_outside_jwt_mode(
    auth_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("AUTH_MODE", "api_key")
    monkeypatch.setenv("ENV", "production")
    app.dependency_overrides[get_db] = lambda: MagicMock()

    response = auth_client.post(
        "/api/auth/login",
        json={"email": "scientist@example.com", "password": LOGIN_PASSWORD},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == {"code": "session_login_unavailable"}


@pytest.mark.parametrize(
    "headers_for_attempt",
    [
        pytest.param(lambda attempt: {"X-Forwarded-For": "203.0.113.77"}, id="one-client"),
        pytest.param(
            lambda attempt: {"X-Forwarded-For": f"198.51.100.{attempt}, 203.0.113.9"},
            id="rotating-x-forwarded-for",
        ),
        pytest.param(
            lambda attempt: {"X-Real-IP": "198.51.100.42", "X-Forwarded-For": f"10.0.0.{attempt}"},
            id="forged-x-real-ip",
        ),
    ],
)
def test_login_rate_limit_trips_before_the_general_auth_budget(
    auth_client: TestClient,
    jwt_mode,
    headers_for_attempt,
):
    """Only the last X-Forwarded-For entry is trustworthy; nginx appends the real peer there."""
    burst = int(re.match(r"\s*(\d+)", LOGIN_LIMIT).group(1))
    user = _make_credentialed_user()
    app.dependency_overrides[get_db] = lambda: _credentials_db(user)
    limiter.enabled = True

    statuses = [
        auth_client.post(
            "/api/auth/login",
            json={"email": user.email, "password": "wrong-password-guess"},
            headers=headers_for_attempt(attempt),
        ).status_code
        for attempt in range(burst + 1)
    ]

    assert statuses[:burst] == [401] * burst
    assert statuses[-1] == 429


def test_logout_clears_both_cookies(auth_client: TestClient, jwt_mode):
    user = _make_credentialed_user()
    app.dependency_overrides[get_db] = lambda: _credentials_db(user)
    auth_client.post(
        "/api/auth/login",
        json={"email": user.email, "password": LOGIN_PASSWORD},
    )

    response = auth_client.post("/api/auth/logout")

    assert response.status_code == 204
    assert response.content == b""
    assert _cookie_attributes(response, JWT_ACCESS_COOKIE)["max-age"] == "0"
    cleared_refresh = _cookie_attributes(response, JWT_REFRESH_COOKIE)
    assert cleared_refresh["max-age"] == "0"
    assert cleared_refresh["path"] == "/api/auth"
    assert JWT_ACCESS_COOKIE not in auth_client.cookies
    assert JWT_REFRESH_COOKIE not in auth_client.cookies


def test_logout_succeeds_without_a_session(auth_client: TestClient, jwt_mode):
    response = auth_client.post("/api/auth/logout")

    assert response.status_code == 204


def test_logout_revokes_the_refresh_token_family(auth_client: TestClient, jwt_mode):
    user = _make_user()
    session = _session_for(user.id)
    db = _credentials_db(user, sessions=[session])
    app.dependency_overrides[get_db] = lambda: db

    response = auth_client.post(
        "/api/auth/logout", headers=_refresh_cookie(_current_refresh_token(session))
    )

    assert response.status_code == 204
    assert session.revoked_at is not None
    assert session.revoked_reason == "logout"
    db.commit.assert_called_once()


def test_logout_with_a_dead_refresh_cookie_still_answers_204(auth_client: TestClient, jwt_mode):
    db = _credentials_db(None, sessions=[])
    app.dependency_overrides[get_db] = lambda: db

    response = auth_client.post(
        "/api/auth/logout",
        headers=_refresh_cookie(
            issue_refresh_token(uuid4(), session_id=uuid4(), ttl=timedelta(seconds=-1))
        ),
    )

    assert response.status_code == 204
    db.commit.assert_not_called()


def test_login_refuses_a_cross_origin_browser_request(auth_client: TestClient, jwt_mode):
    user = _make_credentialed_user()
    app.dependency_overrides[get_db] = lambda: _credentials_db(user)

    response = auth_client.post(
        "/api/auth/login",
        json={"email": user.email, "password": LOGIN_PASSWORD},
        headers={"Origin": "https://evil.example"},
    )

    assert response.status_code == 403
    assert response.json()["detail"] == {"code": "untrusted_origin"}
    assert _set_cookie_names(response) == set()


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param({"Origin": "null"}, id="opaque-origin"),
        pytest.param({"Referer": "https://evil.example/steal"}, id="cross-origin-referer"),
    ],
)
def test_login_refuses_an_untrusted_browsing_context(
    auth_client: TestClient,
    jwt_mode,
    headers: dict[str, str],
):
    app.dependency_overrides[get_db] = lambda: MagicMock()

    response = auth_client.post(
        "/api/auth/login",
        json={"email": "scientist@example.com", "password": LOGIN_PASSWORD},
        headers=headers,
    )

    assert response.status_code == 403


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param({"Origin": "http://testserver"}, id="own-origin"),
        pytest.param({}, id="no-origin"),
    ],
)
def test_login_accepts_the_deployments_own_origin(
    auth_client: TestClient,
    jwt_mode,
    headers: dict[str, str],
):
    user = _make_credentialed_user()
    app.dependency_overrides[get_db] = lambda: _credentials_db(user)

    response = auth_client.post(
        "/api/auth/login",
        json={"email": user.email, "password": LOGIN_PASSWORD},
        headers=headers,
    )

    assert response.status_code == 200


def _refresh_cookie(token: str) -> dict[str, str]:
    """Send one refresh cookie explicitly; in the jar a seeded and a rotated cookie collide."""
    return {"Cookie": f"{JWT_REFRESH_COOKIE}={token}"}


def test_refresh_rotates_both_tokens(auth_client: TestClient, jwt_mode):
    user = _make_user()
    session = _session_for(user.id)
    original = _current_refresh_token(session)
    app.dependency_overrides[get_db] = lambda: _credentials_db(
        user, roles=["scientist"], sessions=[session]
    )

    response = auth_client.post("/api/auth/refresh", headers=_refresh_cookie(original))

    assert response.status_code == 200
    assert response.json()["id"] == str(user.id)
    assert response.json()["roles"] == ["scientist"]
    rotated = _cookie_value(response, JWT_REFRESH_COOKIE)
    assert rotated != original
    rotated_claims = decode_token(rotated, TokenType.REFRESH)
    assert rotated_claims.token_id != decode_token(original, TokenType.REFRESH).token_id
    assert rotated_claims.session_id == session.id
    assert session.current_token_id == rotated_claims.token_id
    rotated_access = _cookie_value(response, JWT_ACCESS_COOKIE)
    access_claims = decode_token(rotated_access, TokenType.ACCESS)
    assert access_claims.subject == user.id
    assert access_claims.session_id == session.id
    assert _cookie_attributes(response, JWT_REFRESH_COOKIE)["path"] == "/api/auth"


def test_refresh_refuses_a_rotated_away_token_and_revokes_the_family(
    auth_client: TestClient,
    jwt_mode,
):
    """A replayed refresh token is a leak: refuse it and revoke the family (#510)."""
    user = _make_user()
    session = _session_for(user.id)
    original = _current_refresh_token(session)
    app.dependency_overrides[get_db] = lambda: _credentials_db(user, sessions=[session])
    rotated = auth_client.post("/api/auth/refresh", headers=_refresh_cookie(original))
    assert rotated.status_code == 200
    current = _cookie_value(rotated, JWT_REFRESH_COOKIE)
    # Past the two-tabs grace: this replay is a leak, not a race.
    session.last_rotated_at -= ROTATION_GRACE + timedelta(seconds=1)

    replayed = auth_client.post("/api/auth/refresh", headers=_refresh_cookie(original))

    assert replayed.status_code == 401
    assert replayed.json()["detail"] == {"code": "invalid_refresh_token"}
    assert _cookie_attributes(replayed, JWT_REFRESH_COOKIE)["max-age"] == "0"
    assert session.revoked_at is not None
    assert session.revoked_reason == "reuse_detected"

    after = auth_client.post("/api/auth/refresh", headers=_refresh_cookie(current))
    assert after.status_code == 401
    assert after.json()["detail"] == {"code": "invalid_refresh_token"}


def test_refresh_tolerates_the_just_rotated_token_within_the_grace(
    auth_client: TestClient,
    jwt_mode,
):
    user = _make_user()
    session = _session_for(user.id)
    original = _current_refresh_token(session)
    app.dependency_overrides[get_db] = lambda: _credentials_db(user, sessions=[session])
    first = auth_client.post("/api/auth/refresh", headers=_refresh_cookie(original))
    assert first.status_code == 200
    current = decode_token(_cookie_value(first, JWT_REFRESH_COOKIE), TokenType.REFRESH)

    second = auth_client.post("/api/auth/refresh", headers=_refresh_cookie(original))

    assert second.status_code == 200
    late = decode_token(_cookie_value(second, JWT_REFRESH_COOKIE), TokenType.REFRESH)
    assert late.token_id == current.token_id == session.current_token_id
    assert session.revoked_at is None

    third = auth_client.post(
        "/api/auth/refresh", headers=_refresh_cookie(_cookie_value(second, JWT_REFRESH_COOKIE))
    )
    assert third.status_code == 200
    assert session.current_token_id != current.token_id
    assert session.previous_token_id == current.token_id


def test_refresh_grace_covers_only_the_most_recent_rotation(auth_client: TestClient, jwt_mode):
    user = _make_user()
    session = _session_for(user.id)
    original = _current_refresh_token(session)
    app.dependency_overrides[get_db] = lambda: _credentials_db(user, sessions=[session])
    first = auth_client.post("/api/auth/refresh", headers=_refresh_cookie(original))
    second = auth_client.post(
        "/api/auth/refresh", headers=_refresh_cookie(_cookie_value(first, JWT_REFRESH_COOKIE))
    )
    assert second.status_code == 200

    replayed = auth_client.post("/api/auth/refresh", headers=_refresh_cookie(original))

    assert replayed.status_code == 401
    assert session.revoked_reason == "reuse_detected"


@pytest.mark.parametrize("state", ["revoked", "unknown-family", "foreign-family", "inactive", "unknown-user"])
def test_refresh_refuses_an_unavailable_identity_or_family(auth_client, jwt_mode, state):
    user = _make_user(is_active=state != "inactive")
    session = _session_for(uuid4() if state == "foreign-family" else user.id,
                           revoked_reason="logout" if state == "revoked" else None)
    db = _credentials_db(None if state == "unknown-user" else user,
                         sessions=[] if state == "unknown-family" else [session])
    app.dependency_overrides[get_db] = lambda: db
    token = issue_refresh_token(user.id, session_id=session.id, token_id=session.current_token_id)
    response = auth_client.post("/api/auth/refresh", headers=_refresh_cookie(token))
    assert response.status_code == 401
    assert response.json()["detail"] == {"code": "invalid_refresh_token"}
    assert _cookie_attributes(response, JWT_ACCESS_COOKIE)["max-age"] == "0"
    if state == "foreign-family":
        assert session.revoked_at is None


def test_refresh_clears_both_cookies_on_an_expired_token(
    auth_client: TestClient,
    jwt_mode,
):
    expired = issue_refresh_token(uuid4(), session_id=uuid4(), ttl=timedelta(seconds=-1))
    app.dependency_overrides[get_db] = lambda: MagicMock()

    response = auth_client.post("/api/auth/refresh", headers=_refresh_cookie(expired))

    assert response.status_code == 401
    assert response.json()["detail"] == {"code": "invalid_refresh_token"}
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert _cookie_attributes(response, JWT_ACCESS_COOKIE)["max-age"] == "0"
    cleared_refresh = _cookie_attributes(response, JWT_REFRESH_COOKIE)
    assert cleared_refresh["max-age"] == "0"
    assert cleared_refresh["path"] == "/api/auth"


@pytest.mark.parametrize(
    "make_headers",
    [
        pytest.param(dict, id="no-refresh-cookie"),
        pytest.param(
            lambda: _refresh_cookie(issue_access_token(uuid4())),
            id="access-token-in-the-refresh-cookie",
        ),
    ],
)
def test_refresh_refuses_a_request_without_a_refresh_token(
    auth_client: TestClient,
    jwt_mode,
    make_headers,
):
    app.dependency_overrides[get_db] = lambda: MagicMock()

    response = auth_client.post("/api/auth/refresh", headers=make_headers())

    assert response.status_code == 401
    assert response.json()["detail"] == {"code": "invalid_refresh_token"}


def test_refresh_is_unavailable_outside_jwt_mode(
    auth_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("AUTH_MODE", "api_key")
    monkeypatch.setenv("ENV", "production")
    app.dependency_overrides[get_db] = lambda: MagicMock()

    response = auth_client.post("/api/auth/refresh")

    assert response.status_code == 503


@pytest.mark.parametrize(
    "submitted",
    ["not-an-address", "has space@example.com", "newline@example.com\nSign-in refused for"],
)
def test_login_refuses_a_value_that_cannot_be_an_account_address(
    auth_client: TestClient,
    jwt_mode,
    submitted: str,
):
    app.dependency_overrides[get_db] = lambda: MagicMock()

    response = auth_client.post(
        "/api/auth/login",
        json={"email": submitted, "password": LOGIN_PASSWORD},
    )

    assert response.status_code == 422


def test_login_refuses_an_unknown_field(auth_client: TestClient, jwt_mode):
    app.dependency_overrides[get_db] = lambda: MagicMock()

    response = auth_client.post(
        "/api/auth/login",
        json={"email": "scientist@example.com", "password": LOGIN_PASSWORD, "admin": True},
    )

    assert response.status_code == 422


def test_refresh_returns_the_workspaces_the_account_can_reach(auth_client: TestClient, jwt_mode):
    user = _make_user()
    session = _session_for(user.id)
    app.dependency_overrides[get_db] = lambda: _credentials_db(
        user,
        roles=["scientist"],
        workspaces=[_workspace_access()],
        sessions=[session],
    )

    response = auth_client.post(
        "/api/auth/refresh",
        headers=_refresh_cookie(_current_refresh_token(session)),
    )

    assert response.status_code == 200
    assert response.json()["active_workspace"]["slug"] == "lab"


def test_login_survives_a_password_the_current_policy_would_reject(
    auth_client: TestClient,
    jwt_mode,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
):
    """A pre-policy password verifies, wants a rehash, and cannot have one; that must not 500."""
    user = _make_credentialed_user()
    app.dependency_overrides[get_db] = lambda: _credentials_db(user)
    monkeypatch.setattr("app.api.endpoints.auth.needs_rehash", lambda stored: True)

    def refuse(_raw):
        raise PasswordPolicyError("Password must be at least 12 characters")

    monkeypatch.setattr("app.api.endpoints.auth.hash_password", refuse)

    with caplog.at_level("WARNING"):
        response = auth_client.post(
            "/api/auth/login",
            json={"email": user.email, "password": LOGIN_PASSWORD},
        )

    assert response.status_code == 200
    assert user.password_hash == suite_password_hash(LOGIN_PASSWORD)
    assert "cannot be rehashed" in caplog.text


def test_the_origin_check_reads_the_scheme_the_browser_saw(auth_client: TestClient, jwt_mode):
    """The wrong end of a chained X-Forwarded-Proto computes http://host and 403s every sign-in."""
    user = _make_credentialed_user()
    app.dependency_overrides[get_db] = lambda: _credentials_db(user)

    response = auth_client.post(
        "/api/auth/login",
        json={"email": user.email, "password": LOGIN_PASSWORD},
        headers={
            "Origin": "https://app.example",
            "Host": "app.example",
            "X-Forwarded-Proto": "https, http",
        },
    )

    assert response.status_code == 200


@pytest.mark.parametrize(
    "configured",
    [
        pytest.param("https://app.example", id="exact"),
        pytest.param("https://app.example/", id="trailing-slash"),
        pytest.param("  https://app.example  ", id="surrounding-whitespace"),
    ],
)
def test_a_configured_origin_is_matched_after_normalisation(
    auth_client: TestClient,
    jwt_mode,
    monkeypatch: pytest.MonkeyPatch,
    configured: str,
):
    monkeypatch.setenv("ALLOWED_ORIGINS", configured)
    user = _make_credentialed_user()
    app.dependency_overrides[get_db] = lambda: _credentials_db(user)

    response = auth_client.post(
        "/api/auth/login",
        json={"email": user.email, "password": LOGIN_PASSWORD},
        headers={"Origin": "https://app.example", "Host": "other.example"},
    )

    assert response.status_code == 200


def test_a_refused_sign_in_names_the_client_and_the_account_state(
    auth_client: TestClient,
    jwt_mode,
    caplog: pytest.LogCaptureFixture,
):
    user = _make_credentialed_user(is_active=False)
    app.dependency_overrides[get_db] = lambda: _credentials_db(user)

    with caplog.at_level("WARNING"):
        response = auth_client.post(
            "/api/auth/login",
            json={"email": user.email, "password": LOGIN_PASSWORD},
            headers={"X-Real-IP": "198.51.100.4"},
        )

    assert response.status_code == 401
    assert "198.51.100.4" in caplog.text
    assert "active=False" in caplog.text
    assert "verified=True" in caplog.text
    assert str(user.id) in caplog.text
    assert user.email not in caplog.text


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param({"Referer": "/dashboard"}, id="relative-referer"),
        pytest.param({"Referer": "about:client"}, id="non-http-referer"),
        pytest.param({"Referer": "not a url at all"}, id="unparseable-referer"),
    ],
)
def test_login_refuses_a_browsing_context_with_no_readable_origin(
    auth_client: TestClient,
    jwt_mode,
    headers: dict[str, str],
    caplog: pytest.LogCaptureFixture,
):
    app.dependency_overrides[get_db] = lambda: MagicMock()

    with caplog.at_level("WARNING"):
        response = auth_client.post(
            "/api/auth/login",
            json={"email": "scientist@example.com", "password": LOGIN_PASSWORD},
            headers=headers,
        )

    assert response.status_code == 403
    assert response.json()["detail"] == {"code": "untrusted_origin"}
    assert "no readable origin" in caplog.text


SIGN_IN_SECRET = "Correct-Horse-Battery-Staple"


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            {"data": {"email": "scientist@example.com", "password": SIGN_IN_SECRET}},
            id="form-encoded",
        ),
        pytest.param(
            {"json": [{"email": "scientist@example.com", "password": SIGN_IN_SECRET}]},
            id="list-of-objects",
        ),
        pytest.param({"json": [SIGN_IN_SECRET]}, id="list-of-bare-strings"),
    ],
)
def test_a_rejected_sign_in_body_does_not_echo_the_password(
    auth_client: TestClient,
    jwt_mode,
    body: dict,
):
    """A body-level failure hands pydantic the raw string, which is the whole credential."""
    app.dependency_overrides[get_db] = lambda: MagicMock()

    response = auth_client.post("/api/auth/login", **body)

    assert response.status_code == 422
    assert SIGN_IN_SECRET not in response.text


def test_a_deactivated_dev_persona_is_not_resolved(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    persona = PERSONAS_BY_KEY["developer"]
    deactivated = User(
        id=persona.id,
        email=persona.email,
        display_name=persona.display_name,
        is_active=False,
    )

    with pytest.raises(HTTPException) as exc_info:
        require_auth(
            request=_make_request(),
            x_api_key=None,
            authorization=None,
            db=_credentials_db(deactivated),
        )

    assert exc_info.value.status_code == 503
    assert exc_info.value.detail == {"code": "development_persona_unavailable"}
