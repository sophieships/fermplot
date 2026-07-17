"""Central workspace role and route-permission enforcement tests."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.core.auth import require_auth
from app.core.authorization import (
    get_scoped_object_or_404,
    require_platform_admin,
    require_workspace_admin,
    require_workspace_scientist,
    require_workspace_technician,
    require_workspace_viewer,
)
from app.db.database import get_db
from app.main import app
from app.schemas.auth import Principal, WorkspaceAccess

REPO_ROOT = Path(__file__).resolve().parents[2]
CONTRACT_PATH = REPO_ROOT / "docs" / "contracts" / "workspace-route-permissions.json"
PERMISSION_DEPENDENCIES = {
    "platform_admin": require_platform_admin,
    "workspace_viewer": require_workspace_viewer,
    "workspace_technician": require_workspace_technician,
    "workspace_scientist": require_workspace_scientist,
    "workspace_admin": require_workspace_admin,
}
ROLE_DEPENDENCIES = {
    "viewer": require_workspace_viewer,
    "technician": require_workspace_technician,
    "scientist": require_workspace_scientist,
    "admin": require_workspace_admin,
}
ROLE_LEVEL = {
    "viewer": 0,
    "technician": 1,
    "scientist": 2,
    "admin": 3,
}


def _principal(
    workspace_role: str | None = "viewer",
    *,
    platform_roles: list[str] | None = None,
    registered: bool = True,
    context_required: bool = False,
) -> Principal:
    workspace = (
        WorkspaceAccess(
            id=uuid4(),
            slug="test-workspace",
            name="Test Workspace",
            role=workspace_role,
        )
        if workspace_role is not None
        else None
    )
    return Principal(
        id=uuid4(),
        display_name="Test User",
        principal_type="user",
        roles=platform_roles or [],
        platform_roles=platform_roles or [],
        active_workspace=workspace,
        context_required=context_required,
        registered=registered,
    )


def _dependency_calls(route: APIRoute) -> set[object]:
    calls: set[object] = set()

    def visit(dependant) -> None:
        for child in dependant.dependencies:
            calls.add(child.call)
            visit(child)

    visit(route.dependant)
    return calls


@pytest.mark.acceptance
@pytest.mark.asyncio
@pytest.mark.parametrize("actual_role", ROLE_LEVEL)
@pytest.mark.parametrize("required_role", ROLE_LEVEL)
async def test_workspace_role_hierarchy(
    monkeypatch: pytest.MonkeyPatch,
    actual_role: str,
    required_role: str,
):
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    dependency = ROLE_DEPENDENCIES[required_role]

    if ROLE_LEVEL[actual_role] >= ROLE_LEVEL[required_role]:
        result = await dependency(principal=_principal(actual_role))
        assert result.active_workspace is not None
    else:
        with pytest.raises(HTTPException) as exc_info:
            await dependency(principal=_principal(actual_role))
        assert exc_info.value.status_code == 403
        assert exc_info.value.detail == {"code": "workspace_permission_denied"}


@pytest.mark.acceptance
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("principal", "expected_status", "expected_code"),
    [
        (
            _principal("admin", context_required=True),
            409,
            "workspace_context_required",
        ),
        (_principal(None), 404, "workspace_not_found"),
        (_principal(None, registered=False), 404, "workspace_not_found"),
    ],
)
async def test_workspace_context_failures_are_stable(
    monkeypatch: pytest.MonkeyPatch,
    principal: Principal,
    expected_status: int,
    expected_code: str,
):
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")

    with pytest.raises(HTTPException) as exc_info:
        await require_workspace_viewer(principal=principal)

    assert exc_info.value.status_code == expected_status
    assert exc_info.value.detail == {"code": expected_code}


@pytest.mark.asyncio
async def test_workspace_gate_is_dormant_before_rollout(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "false")
    legacy_principal = _principal(None, registered=False)

    result = await require_workspace_admin(principal=legacy_principal)

    assert result is legacy_principal


@pytest.mark.asyncio
async def test_platform_admin_does_not_follow_workspace_admin_role(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")

    with pytest.raises(HTTPException) as exc_info:
        await require_platform_admin(principal=_principal("admin"))

    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == {"code": "platform_admin_required"}

    platform_admin = _principal("viewer", platform_roles=["admin"])
    assert await require_platform_admin(principal=platform_admin) is platform_admin


def test_every_route_is_wired_to_its_contract_permission():
    contract = json.loads(CONTRACT_PATH.read_text())
    routes = {
        f"{method} {route.path_format}": route
        for route in app.routes
        if isinstance(route, APIRoute)
        for method in route.methods & {"GET", "POST", "PUT", "PATCH", "DELETE"}
    }

    for operation, permission in contract.items():
        calls = _dependency_calls(routes[operation])
        attached_permissions = {
            name
            for name, dependency in PERMISSION_DEPENDENCIES.items()
            if dependency in calls
        }
        if permission in PERMISSION_DEPENDENCIES:
            assert attached_permissions == {permission}, operation
        elif permission == "authenticated":
            assert require_auth in calls, operation
            assert attached_permissions == set(), operation
        else:
            assert permission == "public"
            assert require_auth not in calls, operation
            assert attached_permissions == set(), operation


@pytest.mark.acceptance
@pytest.mark.parametrize(
    ("method", "path", "payload"),
    [
        ("put", "/api/settings/default_timezone", {"value": "UTC"}),
        ("put", "/api/units/00000000-0000-4000-8000-000000000099", {}),
        ("post", "/api/metrics", {}),
        ("post", "/api/docs/build", None),
        ("get", "/api/docs/schema/tables", None),
        ("get", "/api/audit-logs", None),
    ],
)
def test_company_scientist_cannot_reach_global_admin_surfaces(
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    path: str,
    payload: dict | None,
):
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    app.dependency_overrides[require_auth] = lambda: _principal("scientist")
    app.dependency_overrides[get_db] = lambda: MagicMock()
    try:
        with TestClient(app) as client:
            response = client.request(method, path, json=payload)
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 403
    assert response.json()["detail"] == {"code": "platform_admin_required"}


def test_scoped_object_lookup_uses_one_generic_not_found_response(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    model = MagicMock()
    model.id = MagicMock()
    model.workspace_id = MagicMock()
    query = MagicMock()
    query.filter.return_value.first.return_value = None
    db = MagicMock()
    db.query.return_value = query

    with pytest.raises(HTTPException) as exc_info:
        get_scoped_object_or_404(
            db,
            model,
            uuid4(),
            _principal("viewer"),
        )

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == {"code": "object_not_found"}


def test_production_cors_allows_workspace_header_and_patch():
    with TestClient(app) as client:
        response = client.options(
            "/api/runs",
            headers={
                "Origin": "http://localhost:3100",
                "Access-Control-Request-Method": "PATCH",
                "Access-Control-Request-Headers": "X-Workspace-ID",
            },
        )

    assert response.status_code == 200
    assert "x-workspace-id" in response.headers["access-control-allow-headers"].lower()
    assert "PATCH" in response.headers["access-control-allow-methods"]
