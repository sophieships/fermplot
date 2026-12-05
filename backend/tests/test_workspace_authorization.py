"""Central workspace role and route-permission enforcement tests."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute, RouteContext, iter_route_contexts
from fastapi.testclient import TestClient

from app.core.auth import require_auth
from app.core.authorization import (
    require_platform_admin,
    require_workspace_admin,
    require_workspace_scientist,
    require_workspace_technician,
    require_workspace_viewer,
)
from app.main import app
from app.schemas.auth import Principal, WorkspaceAccess

pytestmark = pytest.mark.core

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
REACHES = {
    "viewer": {"viewer"},
    "technician": {"viewer", "technician"},
    "scientist": {"viewer", "technician", "scientist"},
    "admin": {"viewer", "technician", "scientist", "admin"},
    "owner": set(),
    None: set(),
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


def _dependency_calls(route: RouteContext) -> set[object]:
    calls: set[object] = set()

    def visit(dependant) -> None:
        for child in dependant.dependencies:
            calls.add(child.call)
            visit(child)

    visit(route.dependant)
    return calls


@pytest.mark.acceptance
@pytest.mark.parametrize("actual_role", REACHES)
@pytest.mark.parametrize("required_role", ROLE_DEPENDENCIES)
def test_workspace_role_hierarchy(
    actual_role: str | None,
    required_role: str,
):
    dependency = ROLE_DEPENDENCIES[required_role]
    principal = _principal("viewer")
    principal.active_workspace = principal.active_workspace.model_copy(update={"role": actual_role})

    if required_role in REACHES[actual_role]:
        result = dependency(principal=principal)
        assert result.active_workspace is not None
    else:
        with pytest.raises(HTTPException) as exc_info:
            dependency(principal=principal)
        assert exc_info.value.status_code == 403
        assert exc_info.value.detail == {"code": "workspace_permission_denied"}


@pytest.mark.acceptance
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
def test_workspace_context_failures_are_stable(
    principal: Principal,
    expected_status: int,
    expected_code: str,
):

    with pytest.raises(HTTPException) as exc_info:
        require_workspace_viewer(principal=principal)

    assert exc_info.value.status_code == expected_status
    assert exc_info.value.detail == {"code": expected_code}


def test_platform_admin_does_not_follow_workspace_admin_role():

    with pytest.raises(HTTPException) as exc_info:
        require_platform_admin(principal=_principal("admin"))

    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == {"code": "platform_admin_required"}

    platform_admin = _principal("viewer", platform_roles=["admin"])
    assert require_platform_admin(principal=platform_admin) is platform_admin


def test_every_route_is_wired_to_its_contract_permission():
    contract = json.loads(CONTRACT_PATH.read_text())
    routes = {
        f"{method} {route.path_format}": route
        for route in iter_route_contexts(app.routes)
        if isinstance(route.original_route, APIRoute) and route.methods
        for method in route.methods & {"GET", "POST", "PUT", "PATCH", "DELETE"}
    }

    for operation, permission in contract.items():
        calls = _dependency_calls(routes[operation])
        attached_permissions = {
            name for name, dependency in PERMISSION_DEPENDENCIES.items() if dependency in calls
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


@pytest.mark.parametrize(
    ("method", "denied_role", "allowed_role"),
    [
        ("PATCH", "viewer", "scientist"),
        ("PATCH", "technician", "scientist"),
        ("DELETE", "scientist", "admin"),
    ],
)
def test_run_mutations_enforce_their_permission_gate(method, denied_role, allowed_role):
    route = next(
        route
        for route in iter_route_contexts(app.routes)
        if isinstance(route.original_route, APIRoute)
        and route.path_format == "/api/runs/{run_id}"
        and route.methods
        and method in route.methods
    )
    gates = {
        dependency.call
        for dependency in route.dependant.dependencies
        if getattr(dependency.call, "__name__", "").startswith("require_workspace_")
    }
    assert len(gates) == 1, gates
    (dependency,) = gates
    assert dependency is ROLE_DEPENDENCIES[allowed_role]

    with pytest.raises(HTTPException) as exc_info:
        dependency(principal=_principal(denied_role))

    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == {"code": "workspace_permission_denied"}

    allowed = _principal(allowed_role)
    assert dependency(principal=allowed) is allowed


@pytest.mark.acceptance
@pytest.mark.parametrize(
    ("method", "path", "payload"),
    [
        ("put", "/api/settings/default_timezone", {"value": "UTC"}),
        ("put", "/api/units/00000000-0000-4000-8000-000000000099", {}),
        ("post", "/api/metrics", {}),
        ("get", "/api/docs/schema/tables", None),
        ("get", "/api/audit-logs", None),
        ("get", "/api/docs/schema", None),
        ("put", "/api/metrics/any_metric", {}),
        ("delete", "/api/metrics/any_metric", None),
        ("post", "/api/metrics/any_metric/review", None),
        (
            "put",
            "/api/metric-types/00000000-0000-4000-8000-000000000099/quality-rules",
            {"quality_rules": []},
        ),
    ],
)
def test_company_scientist_cannot_reach_global_admin_surfaces(
    method: str,
    path: str,
    payload: dict | None,
    api_client,
):
    client = api_client(principal=_principal("scientist"), db=MagicMock())
    response = client.request(method, path, json=payload)

    assert response.status_code == 403
    assert response.json()["detail"] == {"code": "platform_admin_required"}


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
