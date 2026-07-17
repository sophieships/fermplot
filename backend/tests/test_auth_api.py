"""Tests for auth principal resolution and the auth API."""

import hashlib
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError
from starlette.requests import Request

from app.core.auth import (
    ANONYMOUS_PRINCIPAL_ID,
    DEV_PRINCIPAL_ID,
    get_current_actor,
    require_auth,
    _resolve_service_principal,
)
from app.db.database import get_db
from app.main import app
from app.models.domain import ServicePrincipal


def _make_request(
    method: str = "GET",
    path: str = "/api/auth/me",
) -> Request:
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "headers": [],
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
