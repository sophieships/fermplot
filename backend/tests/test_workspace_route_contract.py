"""Contract coverage for workspace route authorization classification."""

from __future__ import annotations

import json
from pathlib import Path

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
    read_scopes = json.loads(READ_SCOPE_PATH.read_text())
    read_operations = {
        f"{method.upper()} {path}"
        for path, path_item in app.openapi()["paths"].items()
        for method in path_item
        if method == "get"
    } | {
        "POST /api/metrics/resolve",
        "POST /api/runs/compare",
    }

    assert set(read_scopes) == read_operations
    assert {entry["scope"] for entry in read_scopes.values()} <= {
        "public",
        "identity",
        "global",
        "platform_admin",
        "workspace",
    }
    assert all(entry["owner"] for entry in read_scopes.values())
