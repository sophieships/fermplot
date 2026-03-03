"""Regression tests for ingestion endpoint auth wiring."""

import inspect

from fastapi.params import Depends as DependsParam
from fastapi.routing import APIRoute

from app.api.endpoints.ingestion import get_ingestion_job, list_run_ingestions, router
from app.core.auth import require_auth


def _assert_signature_requires_auth(func) -> None:
    actor_param = inspect.signature(func).parameters["actor"]
    assert isinstance(actor_param.default, DependsParam)
    assert actor_param.default.dependency is require_auth


def _get_route(path: str, method: str) -> APIRoute:
    for route in router.routes:
        if isinstance(route, APIRoute) and route.path == path and method in route.methods:
            return route
    raise AssertionError(f"Route not found: {method} {path}")


def test_list_run_ingestions_signature_requires_auth():
    _assert_signature_requires_auth(list_run_ingestions)


def test_get_ingestion_job_signature_requires_auth():
    _assert_signature_requires_auth(get_ingestion_job)


def test_ingestion_get_routes_include_require_auth_dependency():
    list_route = _get_route("/runs/{run_id}/ingestions", "GET")
    detail_route = _get_route("/ingestions/{job_id}", "GET")

    assert any(dep.call is require_auth for dep in list_route.dependant.dependencies)
    assert any(dep.call is require_auth for dep in detail_route.dependant.dependencies)
