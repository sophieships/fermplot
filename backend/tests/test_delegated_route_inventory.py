"""Every API operation is classified for delegated credentials and runs the delegated guard."""

from __future__ import annotations

import pytest
from fastapi.routing import APIRoute, iter_route_contexts

from app.api.endpoints.api_tokens import require_holder_access, require_minting_access
from app.api.nul_characters import refuse_nul_characters
from app.auth import enforce_delegated_policy
from app.core.delegated_inventory import (
    ALLOWED_OPERATIONS,
    CLASSIFIED_OPERATIONS,
    DENIED_OPERATIONS,
)
from app.main import app

pytestmark = pytest.mark.core

HTTP_METHODS = {"get", "post", "put", "patch", "delete"}
UNGUARDED_PATHS = {"/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"}
CREDENTIAL_MANAGEMENT = (
    "GET /api/api-tokens",
    "POST /api/api-tokens",
    "POST /api/api-tokens/{token_id}/revoke",
)


def _operations() -> set[str]:
    return {
        f"{method.upper()} {path}"
        for path, path_item in app.openapi()["paths"].items()
        for method in path_item
        if method in HTTP_METHODS
    }


def _dependency_calls(dependant) -> set:
    calls = set()
    for sub in dependant.dependencies:
        calls.add(sub.call)
        calls |= _dependency_calls(sub)
    return calls


def test_every_openapi_operation_has_a_delegation_classification():
    operations = _operations()

    assert operations == CLASSIFIED_OPERATIONS
    assert not (set(ALLOWED_OPERATIONS) & DENIED_OPERATIONS)


def test_only_the_documentation_routes_escape_the_openapi_inventory():
    unguarded = {
        route.path
        for route in iter_route_contexts(app.routes)
        if not isinstance(route.original_route, APIRoute)
    }

    assert unguarded == UNGUARDED_PATHS


def test_every_api_route_runs_the_delegated_guard_and_refuses_nul_characters():
    routes = [
        route
        for route in iter_route_contexts(app.routes)
        if isinstance(route.original_route, APIRoute)
    ]

    assert len(routes) == len(CLASSIFIED_OPERATIONS)
    for route in routes:
        calls = _dependency_calls(route.dependant)
        assert {enforce_delegated_policy, refuse_nul_characters} <= calls, route.path


def test_every_credential_management_route_runs_the_agent_access_gate():
    routes = {
        f"{method} {route.path_format}": route
        for route in iter_route_contexts(app.routes)
        if isinstance(route.original_route, APIRoute) and route.methods
        for method in route.methods
    }

    for operation in CREDENTIAL_MANAGEMENT:
        calls = _dependency_calls(routes[operation].dependant)
        assert {require_holder_access, require_minting_access} & calls, operation
