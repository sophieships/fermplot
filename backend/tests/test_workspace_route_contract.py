"""Contract coverage for workspace route authorization classification."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.routing import APIRoute

from app.main import app

REPO_ROOT = Path(__file__).resolve().parents[2]
CONTRACT_PATH = (
    REPO_ROOT / "docs" / "contracts" / "workspace-route-permissions.json"
)
READ_SCOPE_PATH = REPO_ROOT / "docs" / "contracts" / "workspace-read-scopes.json"
HTTP_METHODS = {"get", "post", "put", "patch", "delete"}
PERMISSIONS = {
    "public",
    "authenticated",
    "platform_admin",
    "workspace_viewer",
    "workspace_technician",
    "workspace_scientist",
    "workspace_admin",
}
READ_SCOPES = {
    "public",
    "identity",
    "global",
    "platform_admin",
    "workspace",
}
ACCESS_PATHS_BY_SCOPE = {
    "public": {"public"},
    "identity": {"principal_context"},
    "global": {"authenticated_global"},
    "platform_admin": {"platform_admin_global"},
    "workspace": {
        "workspace_query_filter",
        "workspace_parent_guard",
        "workspace_batch_guard",
    },
}
PERMISSIONS_BY_SCOPE = {
    "public": {"public"},
    "identity": {"authenticated"},
    "global": {"authenticated"},
    "platform_admin": {"platform_admin"},
    "workspace": {"workspace_viewer", "workspace_scientist", "workspace_admin"},
}
HIDDEN_SEMANTICS_BY_SCOPE = {
    "public": "public",
    "identity": "authenticated_principal",
    "global": "authenticated_global",
    "platform_admin": "platform_admin_global",
}
BATCH_GUARD_HIDDEN_CODES = {
    "GET /api/experiments/{experiment_id}/responses/{response_id}/history": "not_found",
    "GET /api/experiments/{experiment_id}/responses/{response_id}/diff": "not_found",
    "POST /api/runs/compare": "comparison_runs_not_found",
    "POST /api/scientific-queries": "not_found",
    "POST /api/scientific-queries/estimate": "not_found",
    "POST /api/artifacts/preview": "not_found",
    "POST /api/templates/{key}/preview": "not_found",
}
DEPENDENCY_BY_PERMISSION = {
    "authenticated": "require_auth",
    "platform_admin": "require_platform_admin",
    "workspace_viewer": "require_workspace_viewer",
    "workspace_scientist": "require_workspace_scientist",
    "workspace_admin": "require_workspace_admin",
}


def _dependency_names(route: APIRoute) -> set[str]:
    names: set[str] = set()
    pending = list(route.dependant.dependencies)
    while pending:
        dependency = pending.pop()
        call = dependency.call
        if call is not None:
            names.add(getattr(call, "__name__", str(call)))
        pending.extend(dependency.dependencies)
    return names


def test_every_openapi_operation_has_one_permission():
    contract = json.loads(CONTRACT_PATH.read_text())
    operations = {
        f"{method.upper()} {path}"
        for path, path_item in app.openapi()["paths"].items()
        for method in path_item
        if method in HTTP_METHODS
    }

    assert set(contract) == operations
    assert set(contract.values()) <= PERMISSIONS


def test_row_count_surface_requires_platform_admin():
    contract = json.loads(CONTRACT_PATH.read_text())

    assert contract["GET /api/docs/schema/tables"] == "platform_admin"


def test_every_read_operation_has_one_scope_classification():
    permissions = json.loads(CONTRACT_PATH.read_text())
    read_scopes = json.loads(READ_SCOPE_PATH.read_text())
    read_operations = {
        f"{method.upper()} {path}"
        for path, path_item in app.openapi()["paths"].items()
        for method in path_item
        if method == "get"
    } | {
        # POST paths that read: the body carries the selection, and nothing is written.
        "POST /api/metrics/resolve",
        "POST /api/runs/compare",
        "POST /api/experiments/{experiment_id}/responses/preview",
        "POST /api/scientific-queries",
        "POST /api/scientific-queries/estimate",
        "POST /api/artifacts/preview",
        "POST /api/templates/{key}/preview",
    }

    assert set(read_scopes) == read_operations
    for operation, entry in read_scopes.items():
        assert set(entry) == {
            "scope",
            "owner",
            "access_path",
            "permission",
            "hidden_behavior",
        }
        assert entry["scope"] in READ_SCOPES
        assert entry["owner"]
        assert entry["access_path"] in ACCESS_PATHS_BY_SCOPE[entry["scope"]]
        assert entry["permission"] in PERMISSIONS_BY_SCOPE[entry["scope"]]
        assert entry["permission"] == permissions[operation]

        hidden_behavior = entry["hidden_behavior"]
        if entry["scope"] != "workspace":
            assert hidden_behavior == {
                "semantics": HIDDEN_SEMANTICS_BY_SCOPE[entry["scope"]]
            }
            continue

        if hidden_behavior.get("semantics") == "foreign_rows_excluded":
            assert hidden_behavior == {"semantics": "foreign_rows_excluded"}
            assert entry["access_path"] == "workspace_query_filter"
        else:
            assert hidden_behavior["status"] == 404
            assert hidden_behavior["code"] in {
                "not_found",
                "comparison_runs_not_found",
            }
            assert set(hidden_behavior) == {"status", "code"}

        if entry["access_path"] == "workspace_batch_guard":
            assert hidden_behavior == {
                "status": 404,
                "code": BATCH_GUARD_HIDDEN_CODES[operation],
            }


def test_read_permissions_match_actual_route_dependencies():
    read_scopes = json.loads(READ_SCOPE_PATH.read_text())
    routes = {
        f"{method} {route.path_format}": route
        for route in app.routes
        if isinstance(route, APIRoute)
        for method in route.methods
    }

    for operation, entry in read_scopes.items():
        permission = entry["permission"]
        expected_dependency = DEPENDENCY_BY_PERMISSION.get(permission)
        if expected_dependency is None:
            continue
        assert expected_dependency in _dependency_names(routes[operation]), operation
