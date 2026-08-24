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
    ANONYMOUS_PRINCIPAL_ID,
    DEV_PRINCIPAL_ID,
    INVALID_SESSION_TOKEN_DETAIL,
    JWT_ACCESS_COOKIE,
    MISSING_SESSION_TOKEN_DETAIL,
    PRINCIPAL_DEACTIVATED_DETAIL,
    get_current_actor,
    require_auth,
    _resolve_service_principal,
)
from app.core.passwords import PasswordPolicyError, hash_password, verify_password
from app.core.rate_limit import LOGIN_LIMIT, limiter
from app.core.tokens import (
    InvalidToken,
    TokenType,
    access_ttl,
    decode_token,
    issue_access_token,
    issue_refresh_token,
    refresh_ttl,
)
from app.api.endpoints.auth import JWT_REFRESH_COOKIE
from app.services.sessions import ROTATION_GRACE
from tests.identity_doubles import FakeQuery, matches_criterion
from app.db.database import get_db
from app.db.seeds.workspaces import PERSONAS_BY_KEY
from app.main import app
from app.models.domain import ServicePrincipal, User, UserSession, Workspace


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
def auth_client():
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_require_auth_returns_service_principal(monkeypatch: pytest.MonkeyPatch):
    """Should resolve a registered service principal and its roles."""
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

    principal = await require_auth(
        request=_make_request(),
        x_api_key=api_key,
        authorization=None,
        db=_make_db(service_principal=service_principal, roles=["admin", "viewer"]),
    )

    assert principal.id == service_principal.id
    assert principal.display_name == "Automation Worker"
    assert principal.principal_type == "service"
    assert principal.roles == ["admin", "viewer"]


@pytest.mark.asyncio
async def test_require_auth_accepts_bearer_token(monkeypatch: pytest.MonkeyPatch):
    """Should authenticate API keys passed via Authorization bearer header."""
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

    principal = await require_auth(
        request=_make_request(),
        x_api_key=None,
        authorization=f"Bearer {api_key}",
        db=_make_db(service_principal=service_principal, roles=["viewer"]),
    )

    assert principal.id == service_principal.id
    assert principal.roles == ["viewer"]


@pytest.mark.asyncio
async def test_require_auth_returns_synthetic_principal_without_record(
    monkeypatch: pytest.MonkeyPatch,
):
    """Should fall back to the legacy API-key principal when no record exists."""
    api_key = "legacy-key"
    api_key_hash = hashlib.sha256(api_key.encode()).hexdigest()

    monkeypatch.setenv("AUTH_MODE", "api_key")
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("API_KEY_HASH", api_key_hash)

    principal = await require_auth(
        request=_make_request(),
        x_api_key=api_key,
        authorization=None,
        db=_make_db(),
    )

    assert principal.display_name == f"api_key:{api_key_hash[:12]}"
    assert principal.principal_type == "service"
    assert principal.roles == []


@pytest.mark.asyncio
async def test_require_auth_returns_503_on_principal_lookup_db_error(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
):
    """Should raise 503 when principal lookup fails."""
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
        await require_auth(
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
    """Should raise 503 when role lookup fails for a registered principal."""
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


@pytest.mark.asyncio
async def test_require_auth_rejects_invalid_key(monkeypatch: pytest.MonkeyPatch):
    """Should reject an invalid API key with 401."""
    monkeypatch.setenv("AUTH_MODE", "api_key")
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("API_KEY_HASH", hashlib.sha256(b"correct-key").hexdigest())

    with pytest.raises(HTTPException) as exc_info:
        await require_auth(
            request=_make_request(),
            x_api_key="wrong-key",
            authorization=None,
            db=MagicMock(),
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == "Invalid API key"


@pytest.mark.asyncio
async def test_require_auth_rejects_inactive_service_principal(
    monkeypatch: pytest.MonkeyPatch,
):
    """Should reject API keys tied to inactive service principals."""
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
        await require_auth(
            request=_make_request(),
            x_api_key=api_key,
            authorization=None,
            db=_make_db(service_principal=inactive_principal),
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == "Principal deactivated"


@pytest.mark.asyncio
async def test_require_auth_rejects_missing_key(monkeypatch: pytest.MonkeyPatch):
    """Should reject missing credentials with 401."""
    monkeypatch.setenv("AUTH_MODE", "api_key")
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("API_KEY_HASH", hashlib.sha256(b"correct-key").hexdigest())

    with pytest.raises(HTTPException) as exc_info:
        await require_auth(
            request=_make_request(),
            x_api_key=None,
            authorization=None,
            db=MagicMock(),
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == "Missing API key"


@pytest.mark.asyncio
async def test_require_auth_returns_dev_principal_when_disabled(
    monkeypatch: pytest.MonkeyPatch,
):
    """Should return the fixed dev principal when auth is disabled."""
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("ENV", "development")
    # Persona selection also needs the workspace flag; pinned so an ambient
    # WORKSPACE_ENFORCEMENT_ENABLED cannot decide which branch this exercises.
    monkeypatch.delenv("WORKSPACE_ENFORCEMENT_ENABLED", raising=False)

    principal = await require_auth(
        request=_make_request(),
        x_api_key=None,
        authorization=None,
        db=MagicMock(),
    )

    assert principal.id == DEV_PRINCIPAL_ID
    assert principal.display_name == "dev"
    assert principal.roles == ["admin"]


@pytest.mark.asyncio
async def test_get_current_actor_returns_anonymous_when_unauthenticated(
    monkeypatch: pytest.MonkeyPatch,
):
    """Should return the fixed anonymous principal without credentials."""
    monkeypatch.setenv("AUTH_MODE", "api_key")
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("API_KEY_HASH", hashlib.sha256(b"correct-key").hexdigest())

    principal = await get_current_actor(
        request=_make_request(),
        x_api_key=None,
        authorization=None,
        db=MagicMock(),
    )

    assert principal.id == ANONYMOUS_PRINCIPAL_ID
    assert principal.display_name == "anonymous"
    assert principal.roles == []


@pytest.mark.asyncio
async def test_get_current_actor_returns_authenticated_principal(
    monkeypatch: pytest.MonkeyPatch,
):
    """Should resolve the authenticated principal for valid credentials."""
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

    principal = await get_current_actor(
        request=_make_request(),
        x_api_key=api_key,
        authorization=None,
        db=_make_db(service_principal=service_principal, roles=["viewer"]),
    )

    assert principal.id == service_principal.id
    assert principal.display_name == "Automation Worker"
    assert principal.roles == ["viewer"]


@pytest.mark.asyncio
async def test_get_current_actor_warns_and_returns_anonymous_for_invalid_key(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
):
    """Should log invalid credentials before downgrading to anonymous."""
    monkeypatch.setenv("AUTH_MODE", "api_key")
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("API_KEY_HASH", hashlib.sha256(b"correct-key").hexdigest())

    with caplog.at_level("WARNING"):
        principal = await get_current_actor(
            request=_make_request(),
            x_api_key="wrong-key",
            authorization=None,
            db=MagicMock(),
        )

    assert principal.id == ANONYMOUS_PRINCIPAL_ID
    assert "Authentication downgraded to anonymous: invalid API key" in caplog.text


@pytest.mark.asyncio
async def test_get_current_actor_rejects_inactive_service_principal(
    monkeypatch: pytest.MonkeyPatch,
):
    """Should reject inactive principals instead of downgrading to anonymous."""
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
        await get_current_actor(
            request=_make_request(),
            x_api_key=api_key,
            authorization=None,
            db=_make_db(service_principal=inactive_principal),
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == "Principal deactivated"


@pytest.mark.asyncio
async def test_require_auth_logs_dev_api_key_fallback(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
):
    """Should warn when DEV_API_KEY is used for authentication."""
    api_key = "dev-key"

    monkeypatch.setenv("AUTH_MODE", "api_key")
    monkeypatch.setenv("ENV", "development")
    monkeypatch.delenv("API_KEY_HASH", raising=False)
    monkeypatch.setenv("DEV_API_KEY", api_key)

    with caplog.at_level("WARNING"):
        principal = await require_auth(
            request=_make_request(),
            x_api_key=api_key,
            authorization=None,
            db=_make_db(),
        )

    assert principal.principal_type == "service"
    assert "Using DEV_API_KEY for development" in caplog.text


def test_get_auth_me_returns_resolved_principal(
    auth_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    """Should return the resolved service principal for the current request."""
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
    }


def test_get_auth_me_returns_dev_principal_when_disabled(
    auth_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    """Should surface the fixed dev principal when auth is disabled."""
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
    }


def test_get_auth_me_requires_auth(
    auth_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    """Should reject unauthenticated requests to /api/auth/me."""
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


def _user_db(user: User | None, roles: list[str] | None = None) -> MagicMock:
    """Build a session that only returns ``user`` when its own ID is queried.

    Evaluates every criterion with its real operator, and requires all of them.
    Comparing the bound value alone let ``User.id != user_id`` pass — a session
    cookie resolving to somebody else's account — which is the impersonation bug
    these tests exist to catch, one lookup over from the sign-in one.
    """
    db = MagicMock()
    user_query = MagicMock()

    def user_filter(*criteria):
        result = MagicMock()
        matches = user is not None and all(
            matches_criterion(user, criterion) for criterion in criteria
        )
        result.first.return_value = user if matches else None
        return result

    user_query.filter.side_effect = user_filter
    role_query = MagicMock()
    role_query.join.return_value.filter.return_value.order_by.return_value.all.return_value = [
        (role_name,) for role_name in (roles or [])
    ]
    _route_queries(db, user_query=user_query, role_query=role_query)
    return db


def _route_queries(
    db: MagicMock,
    *,
    user_query: MagicMock,
    role_query: MagicMock,
    workspace_query: MagicMock | None = None,
    sessions: list[UserSession] | None = None,
) -> None:
    """Answer ``db.query(...)`` by what is asked for, not by call order.

    The session-family lookups (``UserSession``) go through ``FakeQuery`` so
    the real criteria are evaluated against the rows handed in; the user,
    role-name and workspace lookups keep their purpose-built doubles.
    """
    session_rows = list(sessions or [])

    def query(*entities):
        first = entities[0]
        if first is UserSession:
            return FakeQuery(session_rows)
        if first is User:
            return user_query
        if isinstance(first, type) and len(entities) > 1:
            if workspace_query is None:
                raise AssertionError("This double was not given a workspace query")
            return workspace_query
        return role_query

    db.query.side_effect = query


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


@pytest.mark.asyncio
async def test_require_auth_resolves_a_principal_from_the_access_cookie(jwt_mode):
    """Should resolve the user a session cookie names, with platform roles."""
    user = _make_user()

    principal = await require_auth(
        request=_make_request(cookies={JWT_ACCESS_COOKIE: issue_access_token(user.id)}),
        x_api_key=None,
        authorization=None,
        db=_user_db(user, roles=["scientist"]),
    )

    assert principal.id == user.id
    assert principal.principal_type == "user"
    assert principal.email == user.email
    assert principal.roles == ["scientist"]
    assert principal.registered is True


@pytest.mark.asyncio
async def test_require_auth_accepts_a_bearer_session_token(jwt_mode):
    """Should accept a session token from Bearer auth for non-browser clients."""
    user = _make_user()

    principal = await require_auth(
        request=_make_request(),
        x_api_key=None,
        authorization=f"Bearer {issue_access_token(user.id)}",
        db=_user_db(user),
    )

    assert principal.id == user.id


@pytest.mark.asyncio
async def test_require_auth_prefers_the_cookie_over_the_bearer_header(jwt_mode):
    """Should read the cookie first so a stale header cannot shadow the session."""
    user = _make_user()

    principal = await require_auth(
        request=_make_request(cookies={JWT_ACCESS_COOKIE: issue_access_token(user.id)}),
        x_api_key=None,
        authorization=f"Bearer {issue_access_token(uuid4())}",
        db=_user_db(user),
    )

    assert principal.id == user.id


@pytest.mark.asyncio
async def test_require_auth_rejects_a_missing_session_token(jwt_mode):
    """Should challenge a request that carries no session token."""
    with pytest.raises(HTTPException) as exc_info:
        await require_auth(
            request=_make_request(),
            x_api_key=None,
            authorization=None,
            db=MagicMock(),
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == MISSING_SESSION_TOKEN_DETAIL
    assert exc_info.value.headers == {"WWW-Authenticate": "Bearer"}


@pytest.mark.asyncio
async def test_require_auth_rejects_an_expired_session_token(jwt_mode):
    """Should refuse a token whose lifetime has run out."""
    expired = issue_access_token(uuid4(), ttl=timedelta(seconds=-1))

    with pytest.raises(HTTPException) as exc_info:
        await require_auth(
            request=_make_request(cookies={JWT_ACCESS_COOKIE: expired}),
            x_api_key=None,
            authorization=None,
            db=MagicMock(),
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == INVALID_SESSION_TOKEN_DETAIL
    assert exc_info.value.headers == {"WWW-Authenticate": "Bearer"}


@pytest.mark.asyncio
async def test_require_auth_rejects_a_refresh_token_as_an_access_token(jwt_mode):
    """Should refuse a refresh token presented where an access token belongs."""
    with pytest.raises(HTTPException) as exc_info:
        await require_auth(
            request=_make_request(cookies={JWT_ACCESS_COOKIE: issue_refresh_token(uuid4(), session_id=uuid4())}),
            x_api_key=None,
            authorization=None,
            db=MagicMock(),
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == INVALID_SESSION_TOKEN_DETAIL


@pytest.mark.asyncio
async def test_require_auth_rejects_a_token_for_an_unknown_user(jwt_mode):
    """Should refuse a validly signed token whose subject has no user row."""
    with pytest.raises(HTTPException) as exc_info:
        await require_auth(
            request=_make_request(cookies={JWT_ACCESS_COOKIE: issue_access_token(uuid4())}),
            x_api_key=None,
            authorization=None,
            db=_user_db(None),
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == INVALID_SESSION_TOKEN_DETAIL


@pytest.mark.asyncio
async def test_require_auth_rejects_a_deactivated_user(jwt_mode):
    """Should refuse a session token belonging to a deactivated account."""
    user = _make_user(is_active=False)

    with pytest.raises(HTTPException) as exc_info:
        await require_auth(
            request=_make_request(cookies={JWT_ACCESS_COOKIE: issue_access_token(user.id)}),
            x_api_key=None,
            authorization=None,
            db=_user_db(user),
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == PRINCIPAL_DEACTIVATED_DETAIL
    assert exc_info.value.headers == {"WWW-Authenticate": "Bearer"}


@pytest.mark.asyncio
async def test_require_auth_reports_an_unreadable_identity_store(jwt_mode):
    """Should surface a database failure as 503 rather than a failed sign-in."""
    db = MagicMock()
    db.query.side_effect = SQLAlchemyError("connection lost")

    with pytest.raises(HTTPException) as exc_info:
        await require_auth(
            request=_make_request(cookies={JWT_ACCESS_COOKIE: issue_access_token(uuid4())}),
            x_api_key=None,
            authorization=None,
            db=db,
        )

    assert exc_info.value.status_code == 503


@pytest.mark.asyncio
async def test_get_current_actor_resolves_a_session_token(jwt_mode):
    """Should return the token's principal instead of downgrading to anonymous."""
    user = _make_user()

    principal = await get_current_actor(
        request=_make_request(cookies={JWT_ACCESS_COOKIE: issue_access_token(user.id)}),
        x_api_key=None,
        authorization=None,
        db=_user_db(user, roles=["viewer"]),
    )

    assert principal.id == user.id
    assert principal.roles == ["viewer"]


@pytest.mark.asyncio
async def test_get_current_actor_downgrades_an_unusable_session_token(jwt_mode):
    """Should fall back to anonymous when the optional token cannot be trusted."""
    principal = await get_current_actor(
        request=_make_request(cookies={JWT_ACCESS_COOKIE: "not-a-token"}),
        x_api_key=None,
        authorization=None,
        db=MagicMock(),
    )

    assert principal.id == ANONYMOUS_PRINCIPAL_ID


@pytest.mark.asyncio
async def test_get_current_actor_is_anonymous_without_a_session_token(jwt_mode):
    """Should stay anonymous when a JWT-mode request carries no token."""
    principal = await get_current_actor(
        request=_make_request(),
        x_api_key=None,
        authorization=None,
        db=MagicMock(),
    )

    assert principal.id == ANONYMOUS_PRINCIPAL_ID


@pytest.mark.asyncio
async def test_get_current_actor_rejects_a_deactivated_user(jwt_mode):
    """Should refuse a deactivated account rather than treating it as anonymous."""
    user = _make_user(is_active=False)

    with pytest.raises(HTTPException) as exc_info:
        await get_current_actor(
            request=_make_request(cookies={JWT_ACCESS_COOKIE: issue_access_token(user.id)}),
            x_api_key=None,
            authorization=None,
            db=_user_db(user),
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == PRINCIPAL_DEACTIVATED_DETAIL


@pytest.mark.asyncio
async def test_get_current_actor_reports_an_unreadable_identity_store(jwt_mode):
    """Should raise 503 rather than serving anonymous traffic on a database fault.

    The downgrade to anonymous is for credentials that cannot be trusted, not
    for an identity store that cannot be read.
    """
    db = MagicMock()
    db.query.side_effect = SQLAlchemyError("connection lost")

    with pytest.raises(HTTPException) as exc_info:
        await get_current_actor(
            request=_make_request(cookies={JWT_ACCESS_COOKIE: issue_access_token(uuid4())}),
            x_api_key=None,
            authorization=None,
            db=db,
        )

    assert exc_info.value.status_code == 503


@pytest.mark.asyncio
async def test_require_auth_rejects_an_unsigned_token(jwt_mode):
    """Should never accept alg=none, whatever a token claims in its header."""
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
        await require_auth(
            request=_make_request(cookies={JWT_ACCESS_COOKIE: unsigned}),
            x_api_key=None,
            authorization=None,
            db=_user_db(user),
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == INVALID_SESSION_TOKEN_DETAIL


LOGIN_PASSWORD = "correct-horse-battery-staple"
LOGIN_PASSWORD_HASH = hash_password(LOGIN_PASSWORD)


@pytest.fixture(autouse=True)
def _rate_limiter_disabled():
    """Keep the module's many sign-in calls off the shared per-IP login budget.

    The limiter is global state and this module is not always preceded by the
    session ``client`` fixture that disables it, so it is pinned here and
    re-enabled only by the test that measures it.
    """
    previous = limiter.enabled
    limiter.enabled = False
    yield
    limiter.enabled = previous


def _credentials_db(
    user: User | None,
    roles: list[str] | None = None,
    workspaces: list | None = None,
    sessions: list[UserSession] | None = None,
) -> MagicMock:
    """Build a session whose user lookup only matches the address it is given.

    ``sessions`` are the refresh-token families already on record; sign-in adds
    to them through ``db.add`` (a MagicMock here — assert on it), logout
    revokes one of them in place.
    """
    db = MagicMock()
    user_query = MagicMock()

    def user_filter(*criteria):
        result = MagicMock()
        matches = user is not None and all(
            matches_criterion(user, criterion) for criterion in criteria
        )
        result.first.return_value = user if matches else None
        return result

    user_query.filter.side_effect = user_filter
    role_query = MagicMock()
    role_query.join.return_value.filter.return_value.order_by.return_value.all.return_value = [
        (role_name,) for role_name in (roles or [])
    ]
    workspace_query = MagicMock()
    workspace_result = (
        workspace_query.join.return_value.join.return_value.filter.return_value.order_by.return_value
    )
    workspace_result.all.return_value = list(workspaces or [])
    _route_queries(
        db,
        user_query=user_query,
        role_query=role_query,
        workspace_query=workspace_query,
        sessions=sessions,
    )
    return db


def _workspace_access(slug: str = "lab", role: str = "scientist"):
    """One (workspace, role) row as the membership join returns it."""
    return (Workspace(id=uuid4(), slug=slug, name=slug.title(), status="active"), role)


def _make_credentialed_user(is_active: bool = True) -> User:
    return User(
        id=uuid4(),
        email="scientist@example.com",
        display_name="Dr. Ada Scientist",
        password_hash=LOGIN_PASSWORD_HASH,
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
    """Return one Set-Cookie header's attributes, keyed by lower-cased name.

    Values are kept verbatim — Starlette's casing for them is not the contract.
    """
    for header in response.headers.get_list("set-cookie"):
        if header.split("=", 1)[0] != name:
            continue
        attributes: dict[str, str] = {}
        for part in header.split(";")[1:]:
            key, _, value = part.strip().partition("=")
            attributes[key.lower()] = value
        return attributes
    raise AssertionError(f"Response set no {name} cookie")


def test_login_sets_both_session_cookies(
    auth_client: TestClient,
    jwt_mode,
):
    """Should return the principal and set the access and refresh cookies."""
    user = _make_credentialed_user()
    app.dependency_overrides[get_db] = lambda: _credentials_db(user, roles=["scientist"])

    response = auth_client.post(
        "/api/auth/login",
        json={"email": user.email, "password": LOGIN_PASSWORD},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == str(user.id)
    assert body["principal_type"] == "user"
    assert body["roles"] == ["scientist"]
    assert "password_hash" not in body

    access = _cookie_attributes(response, JWT_ACCESS_COOKIE)
    refresh = _cookie_attributes(response, JWT_REFRESH_COOKIE)
    assert "httponly" in access and "httponly" in refresh
    assert access["samesite"].lower() == "lax"
    assert refresh["samesite"].lower() == "lax"
    assert access["path"] == "/"
    assert refresh["path"] == "/api/auth"
    # The access cookie carries the refresh lifetime, not the access one: the
    # frontend middleware reads session presence off this cookie and cannot see
    # the /api/auth-scoped refresh cookie, so a cookie that died with its token
    # turned every navigation after the access token lapsed into a sign-out.
    assert access["max-age"] == str(int(refresh_ttl().total_seconds()))
    assert refresh["max-age"] == str(int(refresh_ttl().total_seconds()))

    claims = decode_token(_cookie_value(response, JWT_ACCESS_COOKIE), TokenType.ACCESS)
    assert claims.subject == user.id
    # ...and the credential inside is still short-lived.
    assert claims.expires_at - claims.issued_at <= access_ttl()


def test_access_cookie_outlives_the_token_it_carries(
    auth_client: TestClient,
    jwt_mode,
):
    """Should keep the access cookie alive for the whole refresh window.

    Regression guard for the sign-out that a client-side navigation used to
    cause once the access token lapsed. ``frontend/src/middleware.ts`` reads
    session presence from this cookie alone — the refresh cookie is scoped to
    ``/api/auth`` and never reaches a page request — so the browser dropping
    it at ``access_ttl`` erased the only evidence the visitor was signed in.
    """
    user = _make_credentialed_user()
    app.dependency_overrides[get_db] = lambda: _credentials_db(user)

    response = auth_client.post(
        "/api/auth/login",
        json={"email": user.email, "password": LOGIN_PASSWORD},
    )

    assert response.status_code == 200
    access_max_age = int(_cookie_attributes(response, JWT_ACCESS_COOKIE)["max-age"])
    assert access_max_age >= int(refresh_ttl().total_seconds())
    assert access_max_age > int(access_ttl().total_seconds())


def test_login_issues_a_refresh_token_of_the_refresh_type(
    auth_client: TestClient,
    jwt_mode,
):
    """Should put a refresh-typed token in the refresh cookie, not a second access one."""
    user = _make_credentialed_user()
    app.dependency_overrides[get_db] = lambda: _credentials_db(user)

    response = auth_client.post(
        "/api/auth/login",
        json={"email": user.email, "password": LOGIN_PASSWORD},
    )

    assert response.status_code == 200
    refresh = _cookie_value(response, JWT_REFRESH_COOKIE)
    assert decode_token(refresh, TokenType.REFRESH).subject == user.id
    with pytest.raises(InvalidToken):
        decode_token(refresh, TokenType.ACCESS)


def test_login_answers_a_wrong_password_and_an_unknown_email_identically(
    auth_client: TestClient,
    jwt_mode,
):
    """Should give one generic refusal so sign-in cannot enumerate accounts."""
    user = _make_credentialed_user()
    app.dependency_overrides[get_db] = lambda: _credentials_db(user)
    wrong_password = auth_client.post(
        "/api/auth/login",
        json={"email": user.email, "password": "not-the-right-password"},
    )

    app.dependency_overrides[get_db] = lambda: _credentials_db(user)
    unknown_email = auth_client.post(
        "/api/auth/login",
        json={"email": "nobody@example.com", "password": LOGIN_PASSWORD},
    )

    assert wrong_password.status_code == unknown_email.status_code == 401
    assert wrong_password.json() == unknown_email.json()
    assert wrong_password.json()["detail"] == {"code": "invalid_credentials"}
    assert JWT_ACCESS_COOKIE not in _set_cookie_names(wrong_password)


def test_login_refuses_a_deactivated_account(auth_client: TestClient, jwt_mode):
    """Should refuse a deactivated user with the same generic body."""
    user = _make_credentialed_user(is_active=False)
    app.dependency_overrides[get_db] = lambda: _credentials_db(user)

    response = auth_client.post(
        "/api/auth/login",
        json={"email": user.email, "password": LOGIN_PASSWORD},
    )

    assert response.status_code == 401
    assert response.json()["detail"] == {"code": "invalid_credentials"}
    assert _set_cookie_names(response) == set()


def test_login_matches_the_stored_address_case_insensitively(
    auth_client: TestClient,
    jwt_mode,
):
    """Should fold the submitted address, since accounts store the lower-case form."""
    user = _make_credentialed_user()
    app.dependency_overrides[get_db] = lambda: _credentials_db(user)

    response = auth_client.post(
        "/api/auth/login",
        json={"email": "  Scientist@Example.COM ", "password": LOGIN_PASSWORD},
    )

    assert response.status_code == 200


def test_login_marks_the_cookies_secure_outside_development(
    auth_client: TestClient,
    jwt_mode,
):
    """Should require HTTPS for the session cookies when ENV is not development."""
    user = _make_credentialed_user()
    app.dependency_overrides[get_db] = lambda: _credentials_db(user)

    response = auth_client.post(
        "/api/auth/login",
        json={"email": user.email, "password": LOGIN_PASSWORD},
    )

    assert "secure" in _cookie_attributes(response, JWT_ACCESS_COOKIE)
    assert "secure" in _cookie_attributes(response, JWT_REFRESH_COOKIE)


def test_login_leaves_the_cookies_insecure_in_development(
    auth_client: TestClient,
    jwt_mode,
    monkeypatch: pytest.MonkeyPatch,
):
    """Should omit Secure in development, where the dev server serves plain HTTP."""
    monkeypatch.setenv("ENV", "development")
    user = _make_credentialed_user()
    app.dependency_overrides[get_db] = lambda: _credentials_db(user)

    response = auth_client.post(
        "/api/auth/login",
        json={"email": user.email, "password": LOGIN_PASSWORD},
    )

    assert "secure" not in _cookie_attributes(response, JWT_ACCESS_COOKIE)
    assert "secure" not in _cookie_attributes(response, JWT_REFRESH_COOKIE)


def test_login_upgrades_a_hash_made_with_superseded_parameters(
    auth_client: TestClient,
    jwt_mode,
    monkeypatch: pytest.MonkeyPatch,
):
    """Should rewrite the stored hash on the successful sign-in that detects it."""
    user = _make_credentialed_user()
    db = _credentials_db(user)
    app.dependency_overrides[get_db] = lambda: db
    monkeypatch.setattr("app.api.endpoints.auth.needs_rehash", lambda stored: True)

    response = auth_client.post(
        "/api/auth/login",
        json={"email": user.email, "password": LOGIN_PASSWORD},
    )

    assert response.status_code == 200
    assert user.password_hash != LOGIN_PASSWORD_HASH
    assert verify_password(LOGIN_PASSWORD, user.password_hash)
    # One commit for the rehash, one for the session family the sign-in opens.
    assert db.commit.call_count == 2


def test_login_still_succeeds_when_the_hash_upgrade_fails(
    auth_client: TestClient,
    jwt_mode,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
):
    """Should not fail an accepted sign-in because the opportunistic rewrite did."""
    user = _make_credentialed_user()
    db = _credentials_db(user)
    # The rehash commit fails; the session commit that follows must not, or
    # there is no sign-in left to succeed.
    db.commit.side_effect = [SQLAlchemyError("write failed"), None]
    app.dependency_overrides[get_db] = lambda: db
    monkeypatch.setattr("app.api.endpoints.auth.needs_rehash", lambda stored: True)

    with caplog.at_level("ERROR"):
        response = auth_client.post(
            "/api/auth/login",
            json={"email": user.email, "password": LOGIN_PASSWORD},
        )

    assert response.status_code == 200
    assert "Failed to store an upgraded password hash" in caplog.text
    db.rollback.assert_called_once()


def test_login_reports_an_unwritable_session_store(auth_client: TestClient, jwt_mode):
    """Should answer 503, not sign in, when the session family cannot be persisted.

    A refresh token whose family was never written would be refused on its
    first refresh; better to say so now than to hand out cookies that die in
    fifteen minutes.
    """
    user = _make_credentialed_user()
    db = _credentials_db(user)
    db.commit.side_effect = SQLAlchemyError("write failed")
    app.dependency_overrides[get_db] = lambda: db

    response = auth_client.post(
        "/api/auth/login",
        json={"email": user.email, "password": LOGIN_PASSWORD},
    )

    assert response.status_code == 503
    assert JWT_REFRESH_COOKIE not in response.cookies
    db.rollback.assert_called()


def test_login_reports_an_unreadable_identity_store(auth_client: TestClient, jwt_mode):
    """Should answer 503 rather than a refusal when the user lookup fails."""
    db = MagicMock()
    db.query.side_effect = SQLAlchemyError("connection lost")
    app.dependency_overrides[get_db] = lambda: db

    response = auth_client.post(
        "/api/auth/login",
        json={"email": "scientist@example.com", "password": LOGIN_PASSWORD},
    )

    assert response.status_code == 503


def test_login_is_unavailable_outside_jwt_mode(
    auth_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    """Should refuse to mint cookies a deployment in another mode never reads."""
    monkeypatch.setenv("AUTH_MODE", "api_key")
    monkeypatch.setenv("ENV", "production")
    app.dependency_overrides[get_db] = lambda: MagicMock()

    response = auth_client.post(
        "/api/auth/login",
        json={"email": "scientist@example.com", "password": LOGIN_PASSWORD},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == {"code": "session_login_unavailable"}


def test_login_rate_limit_trips_before_the_general_auth_budget(
    auth_client: TestClient,
    jwt_mode,
):
    """Should cut off password guessing at the dedicated per-IP login limit."""
    burst = int(re.match(r"\s*(\d+)", LOGIN_LIMIT).group(1))
    user = _make_credentialed_user()
    app.dependency_overrides[get_db] = lambda: _credentials_db(user)
    headers = {"X-Forwarded-For": "203.0.113.77"}
    limiter.enabled = True

    statuses = [
        auth_client.post(
            "/api/auth/login",
            json={"email": user.email, "password": "wrong-password-guess"},
            headers=headers,
        ).status_code
        for _ in range(burst + 1)
    ]

    assert statuses[:burst] == [401] * burst
    assert statuses[-1] == 429


def test_logout_clears_both_cookies(auth_client: TestClient, jwt_mode):
    """Should expire the access and refresh cookies and answer 204."""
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
    """Should stay idempotent rather than reporting there was nothing to clear."""
    response = auth_client.post("/api/auth/logout")

    assert response.status_code == 204


def test_logout_revokes_the_refresh_token_family(auth_client: TestClient, jwt_mode):
    """Should close the family named by the refresh cookie, so no copy of it renews again."""
    user = _make_user()
    session = _session_for(user.id)
    db = _refresh_db(user, sessions=[session])
    app.dependency_overrides[get_db] = lambda: db

    response = auth_client.post(
        "/api/auth/logout", headers=_refresh_cookie(_current_refresh_token(session))
    )

    assert response.status_code == 204
    assert session.revoked_at is not None
    assert session.revoked_reason == "logout"
    db.commit.assert_called_once()


def test_logout_with_a_dead_refresh_cookie_still_answers_204(auth_client: TestClient, jwt_mode):
    """Should not let an expired or unknown token turn sign-out into an error."""
    db = _refresh_db(None, sessions=[])
    app.dependency_overrides[get_db] = lambda: db

    response = auth_client.post(
        "/api/auth/logout",
        headers=_refresh_cookie(
            issue_refresh_token(uuid4(), session_id=uuid4(), ttl=timedelta(seconds=-1))
        ),
    )

    assert response.status_code == 204
    db.commit.assert_not_called()


def test_login_starts_a_session_family_and_signs_its_current_token(
    auth_client: TestClient,
    jwt_mode,
):
    """Should persist one user_sessions row whose current jti is the refresh cookie's."""
    user = _make_credentialed_user()
    db = _credentials_db(user)
    app.dependency_overrides[get_db] = lambda: db

    response = auth_client.post(
        "/api/auth/login",
        json={"email": user.email, "password": LOGIN_PASSWORD},
        headers={"User-Agent": "suite/1.0", "X-Real-IP": "203.0.113.9"},
    )

    assert response.status_code == 200
    added = [call.args[0] for call in db.add.call_args_list]
    [session] = [row for row in added if isinstance(row, UserSession)]
    claims = decode_token(_cookie_value(response, JWT_REFRESH_COOKIE), TokenType.REFRESH)
    assert session.user_id == user.id
    assert claims.session_id == session.id
    assert claims.token_id == session.current_token_id
    assert session.user_agent == "suite/1.0"
    assert session.ip_address == "203.0.113.9"
    assert session.revoked_at is None
    db.commit.assert_called()


def test_login_refuses_a_cross_origin_browser_request(auth_client: TestClient, jwt_mode):
    """Should reject a request a foreign site made with the user's ambient cookies."""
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


def test_login_refuses_an_opaque_origin(auth_client: TestClient, jwt_mode):
    """Should treat a sandboxed frame's ``Origin: null`` as untrusted, not absent."""
    app.dependency_overrides[get_db] = lambda: MagicMock()

    response = auth_client.post(
        "/api/auth/login",
        json={"email": "scientist@example.com", "password": LOGIN_PASSWORD},
        headers={"Origin": "null"},
    )

    assert response.status_code == 403


def test_login_refuses_a_cross_origin_referer(auth_client: TestClient, jwt_mode):
    """Should fall back to Referer when a browser omits Origin."""
    app.dependency_overrides[get_db] = lambda: MagicMock()

    response = auth_client.post(
        "/api/auth/login",
        json={"email": "scientist@example.com", "password": LOGIN_PASSWORD},
        headers={"Referer": "https://evil.example/steal"},
    )

    assert response.status_code == 403


def test_login_accepts_the_deployments_own_origin(auth_client: TestClient, jwt_mode):
    """Should allow the browser's same-origin request without any CORS entry."""
    user = _make_credentialed_user()
    app.dependency_overrides[get_db] = lambda: _credentials_db(user)

    response = auth_client.post(
        "/api/auth/login",
        json={"email": user.email, "password": LOGIN_PASSWORD},
        headers={"Origin": "http://testserver"},
    )

    assert response.status_code == 200


def test_login_accepts_a_configured_cross_origin_frontend(
    auth_client: TestClient,
    jwt_mode,
    monkeypatch: pytest.MonkeyPatch,
):
    """Should allow the origins CORS already lets send credentials."""
    monkeypatch.setenv("ALLOWED_ORIGINS", "https://app.example")
    user = _make_credentialed_user()
    app.dependency_overrides[get_db] = lambda: _credentials_db(user)

    response = auth_client.post(
        "/api/auth/login",
        json={"email": user.email, "password": LOGIN_PASSWORD},
        headers={"Origin": "https://app.example"},
    )

    assert response.status_code == 200


def test_login_allows_a_client_that_declares_no_origin(auth_client: TestClient, jwt_mode):
    """Should let a non-browser API client through: it holds no ambient cookie."""
    user = _make_credentialed_user()
    app.dependency_overrides[get_db] = lambda: _credentials_db(user)

    response = auth_client.post(
        "/api/auth/login",
        json={"email": user.email, "password": LOGIN_PASSWORD},
    )

    assert response.status_code == 200


def test_logout_refuses_a_cross_origin_browser_request(auth_client: TestClient, jwt_mode):
    """Should protect sign-out too: a forced logout is a real nuisance attack."""
    response = auth_client.post(
        "/api/auth/logout",
        headers={"Origin": "https://evil.example"},
    )

    assert response.status_code == 403


def _refresh_db(
    user: User | None,
    roles: list[str] | None = None,
    workspaces: list | None = None,
    sessions: list[UserSession] | None = None,
) -> MagicMock:
    """Build a session for the refresh path, which starts at the token's family.

    ``sessions`` are shared objects: a test hands the same list to every
    request's double so a rotation or a revocation in one request is what the
    next request sees, the way rows in a database would be.
    """
    db = _user_db(user, roles)
    workspace_query = MagicMock()
    workspace_result = (
        workspace_query.join.return_value.join.return_value.filter.return_value.order_by.return_value
    )
    workspace_result.all.return_value = list(workspaces or [])
    # _user_db routed User and role lookups already; re-route with the rest.
    user_query = db.query(User)
    role_query = db.query(MagicMock())
    _route_queries(
        db,
        user_query=user_query,
        role_query=role_query,
        workspace_query=workspace_query,
        sessions=sessions,
    )
    return db


def _refresh_cookie(token: str) -> dict[str, str]:
    """Send one refresh cookie explicitly, bypassing the client's cookie jar.

    The jar keys on name plus domain plus path, so a seeded cookie and the
    rotated one the server sets collide rather than replace each other.
    """
    return {"Cookie": f"{JWT_REFRESH_COOKIE}={token}"}


def test_refresh_rotates_both_tokens(auth_client: TestClient, jwt_mode):
    """Should mint a new access and refresh token, the refresh one with a fresh jti.

    Only the refresh token has a predecessor to compare against here; the access
    token is checked for its subject.
    """
    user = _make_user()
    session = _session_for(user.id)
    original = _current_refresh_token(session)
    app.dependency_overrides[get_db] = lambda: _refresh_db(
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
    # The family moved with it: only the new jti is current from here on.
    assert rotated_claims.session_id == session.id
    assert session.current_token_id == rotated_claims.token_id
    rotated_access = _cookie_value(response, JWT_ACCESS_COOKIE)
    assert decode_token(rotated_access, TokenType.ACCESS).subject == user.id
    assert _cookie_attributes(response, JWT_REFRESH_COOKIE)["path"] == "/api/auth"


def test_refresh_refuses_a_rotated_away_token_and_revokes_the_family(
    auth_client: TestClient,
    jwt_mode,
):
    """Should treat a replayed refresh token as a leak: refuse it and revoke the family (#510).

    A thief and the victim hold the same token; one of them rotates it, the
    other presents the old copy. Whoever that is, the family is revoked, so the
    *current* token — whichever of them holds it — stops working as well. A
    leak must not leave the thief signed in.
    """
    user = _make_user()
    session = _session_for(user.id)
    original = _current_refresh_token(session)
    app.dependency_overrides[get_db] = lambda: _refresh_db(user, sessions=[session])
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

    # The legitimately current token is dead too.
    after = auth_client.post("/api/auth/refresh", headers=_refresh_cookie(current))
    assert after.status_code == 401
    assert after.json()["detail"] == {"code": "invalid_refresh_token"}


def test_refresh_tolerates_the_just_rotated_token_within_the_grace(
    auth_client: TestClient,
    jwt_mode,
):
    """Should answer a second tab's racing refresh with the current token, not a revocation.

    Two tabs send the same refresh token before either has seen the new cookie;
    the second one arrives with the ``jti`` the family just retired. That is
    the rotation grace, not a leak: the family keeps one current token and
    the late tab is handed it.
    """
    user = _make_user()
    session = _session_for(user.id)
    original = _current_refresh_token(session)
    app.dependency_overrides[get_db] = lambda: _refresh_db(user, sessions=[session])
    first = auth_client.post("/api/auth/refresh", headers=_refresh_cookie(original))
    assert first.status_code == 200
    current = decode_token(_cookie_value(first, JWT_REFRESH_COOKIE), TokenType.REFRESH)

    second = auth_client.post("/api/auth/refresh", headers=_refresh_cookie(original))

    assert second.status_code == 200
    late = decode_token(_cookie_value(second, JWT_REFRESH_COOKIE), TokenType.REFRESH)
    assert late.token_id == current.token_id == session.current_token_id
    assert session.revoked_at is None

    # The current token still rotates normally afterwards.
    third = auth_client.post(
        "/api/auth/refresh", headers=_refresh_cookie(_cookie_value(second, JWT_REFRESH_COOKIE))
    )
    assert third.status_code == 200
    assert session.current_token_id != current.token_id
    assert session.previous_token_id == current.token_id


def test_refresh_grace_covers_only_the_most_recent_rotation(auth_client: TestClient, jwt_mode):
    """Should revoke the family for a token two rotations back, however fresh the rotation."""
    user = _make_user()
    session = _session_for(user.id)
    original = _current_refresh_token(session)
    app.dependency_overrides[get_db] = lambda: _refresh_db(user, sessions=[session])
    first = auth_client.post("/api/auth/refresh", headers=_refresh_cookie(original))
    second = auth_client.post(
        "/api/auth/refresh", headers=_refresh_cookie(_cookie_value(first, JWT_REFRESH_COOKIE))
    )
    assert second.status_code == 200

    replayed = auth_client.post("/api/auth/refresh", headers=_refresh_cookie(original))

    assert replayed.status_code == 401
    assert session.revoked_reason == "reuse_detected"


def test_refresh_refuses_a_revoked_session(auth_client: TestClient, jwt_mode):
    """Should refuse the current token of a family that logout or a password change closed."""
    user = _make_user()
    session = _session_for(user.id, revoked_reason="logout")
    app.dependency_overrides[get_db] = lambda: _refresh_db(user, sessions=[session])

    response = auth_client.post(
        "/api/auth/refresh", headers=_refresh_cookie(_current_refresh_token(session))
    )

    assert response.status_code == 401
    assert response.json()["detail"] == {"code": "invalid_refresh_token"}


def test_refresh_refuses_a_token_whose_family_is_unknown(auth_client: TestClient, jwt_mode):
    """Should refuse a validly signed token naming a session row that does not exist."""
    user = _make_user()
    app.dependency_overrides[get_db] = lambda: _refresh_db(user, sessions=[])

    response = auth_client.post(
        "/api/auth/refresh",
        headers=_refresh_cookie(issue_refresh_token(user.id, session_id=uuid4())),
    )

    assert response.status_code == 401


def test_refresh_refuses_a_token_for_another_accounts_family(auth_client: TestClient, jwt_mode):
    """Should refuse a token whose subject is not the family's owner."""
    user = _make_user()
    session = _session_for(uuid4())
    app.dependency_overrides[get_db] = lambda: _refresh_db(user, sessions=[session])

    response = auth_client.post(
        "/api/auth/refresh",
        headers=_refresh_cookie(
            issue_refresh_token(
                user.id, session_id=session.id, token_id=session.current_token_id
            )
        ),
    )

    assert response.status_code == 401
    assert session.revoked_at is None


def test_refresh_clears_both_cookies_on_an_expired_token(
    auth_client: TestClient,
    jwt_mode,
):
    """Should expire the dead session so the client redirects instead of looping."""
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


def test_refresh_refuses_a_request_without_a_refresh_cookie(
    auth_client: TestClient,
    jwt_mode,
):
    """Should refuse rather than treat a missing cookie as an anonymous refresh."""
    app.dependency_overrides[get_db] = lambda: MagicMock()

    response = auth_client.post("/api/auth/refresh")

    assert response.status_code == 401
    assert response.json()["detail"] == {"code": "invalid_refresh_token"}


def test_refresh_refuses_an_access_token(auth_client: TestClient, jwt_mode):
    """Should reject an access token presented where a refresh token belongs."""
    app.dependency_overrides[get_db] = lambda: MagicMock()

    response = auth_client.post(
        "/api/auth/refresh",
        headers=_refresh_cookie(issue_access_token(uuid4())),
    )

    assert response.status_code == 401


def test_login_refuses_a_refresh_token_shaped_password(auth_client: TestClient, jwt_mode):
    """Should treat a refresh token submitted as a password as simply wrong.

    There is no token-type check at sign-in and there should not be: the string
    goes to `verify_password` like any other. This pins that holding a refresh
    token buys nothing here.
    """
    user = _make_credentialed_user()
    app.dependency_overrides[get_db] = lambda: _credentials_db(user)

    response = auth_client.post(
        "/api/auth/login",
        json={"email": user.email, "password": issue_refresh_token(user.id, session_id=uuid4())},
    )

    assert response.status_code == 401
    assert response.json()["detail"] == {"code": "invalid_credentials"}


def test_refresh_refuses_a_deactivated_user(auth_client: TestClient, jwt_mode):
    """Should stop refreshing a session whose account was deactivated meanwhile."""
    user = _make_user(is_active=False)
    session = _session_for(user.id)
    app.dependency_overrides[get_db] = lambda: _refresh_db(user, sessions=[session])

    response = auth_client.post(
        "/api/auth/refresh",
        headers=_refresh_cookie(_current_refresh_token(session)),
    )

    assert response.status_code == 401
    assert _cookie_attributes(response, JWT_ACCESS_COOKIE)["max-age"] == "0"


def test_refresh_refuses_a_token_for_an_unknown_user(auth_client: TestClient, jwt_mode):
    """Should refuse a validly signed token whose subject has no user row."""
    session = _session_for(uuid4())
    app.dependency_overrides[get_db] = lambda: _refresh_db(None, sessions=[session])

    response = auth_client.post(
        "/api/auth/refresh",
        headers=_refresh_cookie(_current_refresh_token(session)),
    )

    assert response.status_code == 401


def test_refresh_reports_an_unreadable_identity_store(auth_client: TestClient, jwt_mode):
    """Should answer 503, not a refusal, when the identity store cannot be read."""
    db = MagicMock()
    db.query.side_effect = SQLAlchemyError("connection lost")
    app.dependency_overrides[get_db] = lambda: db

    response = auth_client.post(
        "/api/auth/refresh",
        headers=_refresh_cookie(issue_refresh_token(uuid4(), session_id=uuid4())),
    )

    assert response.status_code == 503


def test_refresh_refuses_a_cross_origin_browser_request(auth_client: TestClient, jwt_mode):
    """Should apply the same origin check as the other unsafe auth methods."""
    response = auth_client.post(
        "/api/auth/refresh",
        headers={
            **_refresh_cookie(issue_refresh_token(uuid4(), session_id=uuid4())),
            "Origin": "https://evil.example",
        },
    )

    assert response.status_code == 403


def test_refresh_is_unavailable_outside_jwt_mode(
    auth_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    """Should refuse where session cookies are inert, as sign-in does."""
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
    """Should refuse input no account could be stored under.

    This is not an enumeration oracle: it reports only that the submitted value
    is not an address, which the sender already knows. It is also what keeps an
    interior newline out of the sign-in warning log.
    """
    app.dependency_overrides[get_db] = lambda: MagicMock()

    response = auth_client.post(
        "/api/auth/login",
        json={"email": submitted, "password": LOGIN_PASSWORD},
    )

    assert response.status_code == 422


def test_login_refuses_an_unknown_field(auth_client: TestClient, jwt_mode):
    """Should refuse an unrecognised key rather than dropping it."""
    app.dependency_overrides[get_db] = lambda: MagicMock()

    response = auth_client.post(
        "/api/auth/login",
        json={"email": "scientist@example.com", "password": LOGIN_PASSWORD, "admin": True},
    )

    assert response.status_code == 422


def test_the_login_limit_cannot_be_shed_by_rotating_x_forwarded_for(
    auth_client: TestClient,
    jwt_mode,
):
    """Should charge guesses to the peer, not to a header the guesser chooses.

    nginx forwards `X-Forwarded-For` as `$proxy_add_x_forwarded_for`, which
    appends the real peer to whatever the client sent — so the first entry is
    attacker-controlled. Keying on it made this limit, the only brute-force
    control on sign-in, free to bypass.
    """
    burst = int(re.match(r"\s*(\d+)", LOGIN_LIMIT).group(1))
    user = _make_credentialed_user()
    app.dependency_overrides[get_db] = lambda: _credentials_db(user)
    limiter.enabled = True

    statuses = [
        auth_client.post(
            "/api/auth/login",
            json={"email": user.email, "password": "wrong-password-guess"},
            headers={"X-Forwarded-For": f"198.51.100.{attempt}, 203.0.113.9"},
        ).status_code
        for attempt in range(burst + 1)
    ]

    assert statuses[-1] == 429


def test_a_forged_x_real_ip_does_not_outrank_the_proxy(auth_client: TestClient, jwt_mode):
    """Should still throttle when the client invents X-Real-IP.

    nginx overwrites X-Real-IP with the real peer, so a client value only ever
    reaches the app on a deployment with no proxy — where it is the client's own
    address either way. What must not happen is a *rotating* value shedding the
    limit, which is what this pins.
    """
    burst = int(re.match(r"\s*(\d+)", LOGIN_LIMIT).group(1))
    user = _make_credentialed_user()
    app.dependency_overrides[get_db] = lambda: _credentials_db(user)
    limiter.enabled = True

    statuses = [
        auth_client.post(
            "/api/auth/login",
            json={"email": user.email, "password": "wrong-password-guess"},
            headers={"X-Real-IP": "198.51.100.42", "X-Forwarded-For": f"10.0.0.{attempt}"},
        ).status_code
        for attempt in range(burst + 1)
    ]

    assert statuses[-1] == 429


def test_login_returns_the_workspaces_the_account_can_reach(auth_client: TestClient, jwt_mode):
    """Should resolve workspace context, not just the bare principal.

    The client populates its state from this body instead of making a second
    call, so a sign-in that skipped context resolution would silently hand back
    an account with no workspaces.
    """
    user = _make_credentialed_user()
    app.dependency_overrides[get_db] = lambda: _credentials_db(
        user,
        roles=["scientist"],
        workspaces=[_workspace_access()],
    )

    response = auth_client.post(
        "/api/auth/login",
        json={"email": user.email, "password": LOGIN_PASSWORD},
    )

    assert response.status_code == 200
    body = response.json()
    assert [entry["slug"] for entry in body["workspaces"]] == ["lab"]
    assert body["active_workspace"]["slug"] == "lab"


def test_refresh_returns_the_workspaces_the_account_can_reach(auth_client: TestClient, jwt_mode):
    """Should resolve workspace context on the refreshed principal too."""
    user = _make_user()
    session = _session_for(user.id)
    app.dependency_overrides[get_db] = lambda: _refresh_db(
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


def test_login_refuses_an_account_that_has_no_password(auth_client: TestClient, jwt_mode):
    """Should never authenticate a row whose password_hash is NULL.

    Seeded personas and service accounts have no password. The dummy-hash path
    is what makes an unknown email cost the same work as a known one, and the
    stored-hash guard is what stops the dummy plaintext from signing them in.
    """
    user = _make_credentialed_user()
    user.password_hash = None
    app.dependency_overrides[get_db] = lambda: _credentials_db(user)

    response = auth_client.post(
        "/api/auth/login",
        json={"email": user.email, "password": LOGIN_PASSWORD},
    )

    assert response.status_code == 401
    assert response.json()["detail"] == {"code": "invalid_credentials"}
    assert _set_cookie_names(response) == set()


def test_login_survives_a_password_the_current_policy_would_reject(
    auth_client: TestClient,
    jwt_mode,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
):
    """Should accept a correct legacy password it can no longer rehash.

    Reachable by design: sign-in deliberately does not bound password length, so
    an account predating the 12-character floor verifies, wants a rehash, and
    cannot have one. Letting that raise would 500 on a *correct* password.
    """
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
    assert user.password_hash == LOGIN_PASSWORD_HASH
    assert "cannot be rehashed" in caplog.text


def test_the_origin_check_reads_the_scheme_the_browser_saw(auth_client: TestClient, jwt_mode):
    """Should take the client-facing scheme from a chained X-Forwarded-Proto.

    Behind nginx terminating TLS, reading the wrong end of the chain computes
    `http://host` while the browser sends `https://host` — every same-origin
    sign-in from the deployed frontend would 403. A total outage no other test
    would catch.
    """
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


@pytest.mark.parametrize("configured", ["https://app.example/", "  https://app.example  "])
def test_a_configured_origin_is_matched_after_normalisation(
    auth_client: TestClient,
    jwt_mode,
    monkeypatch: pytest.MonkeyPatch,
    configured: str,
):
    """Should match a trailing slash or padding, which is how operators write it.

    A browser never sends either, so without normalisation the entry silently
    matches nothing and the frontend cannot sign in.
    """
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
    """Should log who to block and why the correct password still failed."""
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
    # The account was found, so it is named by ID rather than by address.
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
    """Should refuse, not admit, when a declared origin cannot be parsed.

    An unreadable `Referer` is a browsing context whose origin we could not
    read, not the absence of one. Treating it as absent made the only CSRF
    control fail open — silently, on an input the sender chooses.
    """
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


def test_a_form_encoded_sign_in_does_not_echo_the_password(auth_client: TestClient, jwt_mode):
    """Should not hand back a raw body that could not be parsed at all.

    A client posting the sign-in form instead of JSON fails at the body level,
    where pydantic returns the raw string — no keys to mask, and the whole thing
    is the credential.
    """
    app.dependency_overrides[get_db] = lambda: MagicMock()
    secret = "Correct-Horse-Battery-Staple"

    response = auth_client.post(
        "/api/auth/login",
        data={"email": "scientist@example.com", "password": secret},
    )

    assert response.status_code == 422
    assert secret not in response.text


def test_a_list_shaped_body_does_not_echo_the_password(auth_client: TestClient, jwt_mode):
    """Should mask by key inside a list body.

    Note this does *not* exercise the `whole_body` propagation — these items are
    dicts, so key masking does the work. The sibling test covers that branch.
    """
    app.dependency_overrides[get_db] = lambda: MagicMock()
    secret = "Correct-Horse-Battery-Staple"

    response = auth_client.post(
        "/api/auth/login",
        json=[{"email": "scientist@example.com", "password": secret}],
    )

    assert response.status_code == 422
    assert secret not in response.text


@pytest.mark.asyncio
async def test_a_deactivated_dev_persona_is_not_resolved(monkeypatch: pytest.MonkeyPatch):
    """Should refuse a seeded persona whose account has been deactivated.

    The persona lookup filters on `is_active` as well as the ID. Without a test
    for the deactivated case, dropping that filter changed nothing observable.
    """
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
        await require_auth(
            request=_make_request(),
            x_api_key=None,
            authorization=None,
            db=_user_db(deactivated),
        )

    assert exc_info.value.status_code == 503
    assert exc_info.value.detail == {"code": "development_persona_unavailable"}


def test_a_list_of_bare_strings_is_not_echoed(auth_client: TestClient, jwt_mode):
    """Should redact a top-level array whose items are raw strings.

    The dict-in-a-list case is masked by key, so it never reaches the branch
    that carries `whole_body` down into a list. This is the shape that does.
    """
    app.dependency_overrides[get_db] = lambda: MagicMock()
    secret = "Correct-Horse-Battery-Staple"

    response = auth_client.post("/api/auth/login", json=[secret])

    assert response.status_code == 422
    assert secret not in response.text
