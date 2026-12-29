"""Regression tests for API route event-loop behavior."""

import ast
import inspect
import textwrap
import threading
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient

from app.api.endpoints import runs
from app.auth import authentication
from app.main import app

pytestmark = pytest.mark.core

_TIMEOUT_SECONDS = 30


def test_no_route_is_a_coroutine_without_an_await():
    routes = [
        route
        for route in iter_route_contexts(app.routes)
        if isinstance(route.original_route, APIRoute)
    ]
    violators = []
    dependencies = {}

    def collect_dependencies(dependant):
        for dependency in dependant.dependencies:
            if dependency.call is not None:
                dependencies[id(dependency.call)] = dependency.call
            collect_dependencies(dependency)

    for route in routes:
        collect_dependencies(route.dependant)
        if not inspect.iscoroutinefunction(route.endpoint):
            continue
        tree = ast.parse(inspect.getsource(route.endpoint))
        if any(
            isinstance(node, (ast.Await, ast.AsyncFor, ast.AsyncWith)) for node in ast.walk(tree)
        ):
            continue
        violators.extend(f"{method} {route.path}" for method in sorted(route.methods or []))

    for dependency in dependencies.values():
        if not inspect.iscoroutinefunction(dependency):
            continue
        tree = ast.parse(textwrap.dedent(inspect.getsource(dependency)))
        if any(
            isinstance(node, (ast.Await, ast.AsyncFor, ast.AsyncWith)) for node in ast.walk(tree)
        ):
            continue
        violators.append(f"dependency {dependency.__module__}.{dependency.__qualname__}")

    assert len(routes) > 80
    assert len(dependencies) > 5
    assert not violators, f"Coroutine routes or dependencies without an await: {violators}"


def _check_health_while_summary_waits(
    slow_call_started: threading.Event, health_received: threading.Event
) -> None:
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=1) as executor:
        summary = executor.submit(client.get, "/api/runs/summary", params={"ids": str(uuid4())})
        assert slow_call_started.wait(timeout=_TIMEOUT_SECONDS), "Slow call never started"
        health_response = client.get("/health")
        health_received.set()
        summary_response = summary.result(timeout=_TIMEOUT_SECONDS)

    assert health_response.status_code == 200
    assert summary_response.status_code == 200, summary_response.text


@pytest.mark.integration
@pytest.mark.usefixtures("development_db")
def test_slow_summary_route_does_not_block_health(monkeypatch: pytest.MonkeyPatch):
    summary_started = threading.Event()
    health_received = threading.Event()
    parse_summary_columns = runs.parse_summary_columns

    def slow_parse_summary_columns(columns):
        summary_started.set()
        assert health_received.wait(timeout=_TIMEOUT_SECONDS), (
            "Health check was blocked by the summary route"
        )
        return parse_summary_columns(columns)

    monkeypatch.setattr(runs, "parse_summary_columns", slow_parse_summary_columns)

    _check_health_while_summary_waits(summary_started, health_received)


@pytest.mark.integration
@pytest.mark.usefixtures("development_db")
def test_slow_auth_dependency_does_not_block_health(monkeypatch: pytest.MonkeyPatch):
    auth_started = threading.Event()
    health_received = threading.Event()
    resolve_disabled_principal = authentication._resolve_disabled_principal

    def slow_resolve_disabled_principal(db, request):
        auth_started.set()
        assert health_received.wait(timeout=_TIMEOUT_SECONDS), (
            "Health check was blocked by the auth dependency"
        )
        return resolve_disabled_principal(db, request)

    monkeypatch.setattr(
        authentication, "_resolve_disabled_principal", slow_resolve_disabled_principal
    )

    _check_health_while_summary_waits(auth_started, health_received)
