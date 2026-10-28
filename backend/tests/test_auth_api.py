"""Tests for auth principal resolution and the auth API."""

import hashlib
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock
from uuid import uuid4

import jwt
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from app.core.auth import (
    INVALID_SESSION_TOKEN_DETAIL,
    JWT_ACCESS_COOKIE,
    MISSING_SESSION_TOKEN_DETAIL,
    PRINCIPAL_DEACTIVATED_DETAIL,
    require_auth,
    _resolve_service_principal,
)
from app.core.tokens import (
    issue_access_token,
    issue_refresh_token,
)
from app.api.session_cookies import JWT_REFRESH_COOKIE
from tests.identity_doubles import FakeIdentityDB, ROLE_IDS
from tests.password_fixtures import suite_password_hash
from app.db.database import get_db
from app.db.seeds.workspaces import PERSONAS_BY_KEY
from app.main import app
from app.models.domain import ServicePrincipal, User, UserRole, UserSession


def _cookie_header(cookies: dict[str, str] | None) -> list[tuple[bytes, bytes]]:
    if not cookies:
        return []
    return [(b"cookie", "; ".join(f"{name}={value}" for name, value in cookies.items()).encode())]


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
def auth_client(api_client):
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
    http_request,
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
        request=http_request(path="/api/auth/me"),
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
    http_request,
):
    api_key = "legacy-key"
    api_key_hash = hashlib.sha256(api_key.encode()).hexdigest()

    monkeypatch.setenv("AUTH_MODE", "api_key")
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("API_KEY_HASH", api_key_hash)

    principal = require_auth(
        request=http_request(path="/api/auth/me"),
        x_api_key=api_key,
        authorization=None,
        db=_make_db(),
    )

    assert principal.display_name == f"api_key:{api_key_hash[:12]}"
    assert principal.principal_type == "service"
    assert principal.roles == []


def test_require_auth_returns_503_on_principal_lookup_db_error(
    monkeypatch: pytest.MonkeyPatch,
    http_request,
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

    with pytest.raises(HTTPException) as exc_info:
        require_auth(
            request=http_request(path="/api/auth/me"),
            x_api_key=api_key,
            authorization=None,
            db=db,
        )

    assert exc_info.value.status_code == 503
    assert exc_info.value.detail == "Authentication service temporarily unavailable"


def test_resolve_service_principal_returns_503_on_role_lookup_db_error():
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

    with pytest.raises(HTTPException) as exc_info:
        _resolve_service_principal(db, api_key_hash)

    assert exc_info.value.status_code == 503
    assert exc_info.value.detail == "Authentication service temporarily unavailable"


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
    http_request,
):
    monkeypatch.setenv("AUTH_MODE", "api_key")
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("API_KEY_HASH", hashlib.sha256(b"correct-key").hexdigest())

    with pytest.raises(HTTPException) as exc_info:
        require_auth(
            request=http_request(path="/api/auth/me"),
            x_api_key=x_api_key,
            authorization=None,
            db=MagicMock(),
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == detail


def test_require_auth_rejects_inactive_service_principal(
    monkeypatch: pytest.MonkeyPatch,
    http_request,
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
            request=http_request(path="/api/auth/me"),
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


@pytest.mark.parametrize("source", ["cookie", "bearer", "both"])
def test_require_auth_resolves_the_session_credential(jwt_mode, source, http_request):
    user = _make_user()
    session_id = uuid4()
    token = issue_access_token(user.id, session_id=session_id)
    principal = require_auth(
        request=http_request(
            path="/api/auth/me", headers=_cookie_header({JWT_ACCESS_COOKIE: token} if source != "bearer" else {})
        ),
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
def test_require_auth_rejects_an_unusable_session_token(
    jwt_mode, make_token, detail: str, http_request
):
    cookies = {JWT_ACCESS_COOKIE: make_token()} if make_token else None

    with pytest.raises(HTTPException) as exc_info:
        require_auth(
            request=http_request(path="/api/auth/me", headers=_cookie_header(cookies)),
            x_api_key=None,
            authorization=None,
            db=MagicMock(),
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == detail
    assert exc_info.value.headers == {"WWW-Authenticate": "Bearer"}


def test_require_auth_rejects_a_token_for_an_unknown_user(jwt_mode, http_request):
    with pytest.raises(HTTPException) as exc_info:
        require_auth(
            request=http_request(
                path="/api/auth/me", headers=_cookie_header({JWT_ACCESS_COOKIE: issue_access_token(uuid4())})
            ),
            x_api_key=None,
            authorization=None,
            db=_credentials_db(None),
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == INVALID_SESSION_TOKEN_DETAIL


def test_require_auth_rejects_a_deactivated_user(jwt_mode, http_request):
    user = _make_user(is_active=False)

    with pytest.raises(HTTPException) as exc_info:
        require_auth(
            request=http_request(
                path="/api/auth/me", headers=_cookie_header({JWT_ACCESS_COOKIE: issue_access_token(user.id)})
            ),
            x_api_key=None,
            authorization=None,
            db=_credentials_db(user),
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == PRINCIPAL_DEACTIVATED_DETAIL
    assert exc_info.value.headers == {"WWW-Authenticate": "Bearer"}


def test_require_auth_reports_an_unreadable_identity_store(jwt_mode, http_request):
    db = MagicMock()
    db.query.side_effect = SQLAlchemyError("connection lost")

    with pytest.raises(HTTPException) as exc_info:
        require_auth(
            request=http_request(
                path="/api/auth/me", headers=_cookie_header({JWT_ACCESS_COOKIE: issue_access_token(uuid4())})
            ),
            x_api_key=None,
            authorization=None,
            db=db,
        )

    assert exc_info.value.status_code == 503


def test_require_auth_rejects_an_unsigned_token(jwt_mode, http_request):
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
            request=http_request(
                path="/api/auth/me", headers=_cookie_header({JWT_ACCESS_COOKIE: unsigned})
            ),
            x_api_key=None,
            authorization=None,
            db=_credentials_db(user),
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == INVALID_SESSION_TOKEN_DETAIL


LOGIN_PASSWORD = "correct-horse-battery-staple"


def _credentials_db(user, roles=None, sessions=None):
    role_rows = [UserRole(user_id=user.id, role_id=ROLE_IDS[role]) for role in roles or []]
    identity = FakeIdentityDB(users=[user] if user is not None else [], user_roles=role_rows)
    identity.tables[UserSession] = list(sessions or [])
    return MagicMock(wraps=identity)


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


def test_logout_succeeds_without_a_session(auth_client: TestClient, jwt_mode):
    response = auth_client.post("/api/auth/logout")

    assert response.status_code == 204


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


def _refresh_cookie(token: str) -> dict[str, str]:
    """Send one refresh cookie explicitly; in the jar a seeded and a rotated cookie collide."""
    return {"Cookie": f"{JWT_REFRESH_COOKIE}={token}"}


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


def test_a_deactivated_dev_persona_is_not_resolved(monkeypatch: pytest.MonkeyPatch, http_request):
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("ENV", "development")
    persona = PERSONAS_BY_KEY["developer"]
    deactivated = User(
        id=persona.id,
        email=persona.email,
        display_name=persona.display_name,
        is_active=False,
    )

    with pytest.raises(HTTPException) as exc_info:
        require_auth(
            request=http_request(path="/api/auth/me"),
            x_api_key=None,
            authorization=None,
            db=_credentials_db(deactivated),
        )

    assert exc_info.value.status_code == 503
    assert exc_info.value.detail == {"code": "development_persona_unavailable"}
