"""Regression tests for API route event-loop behavior."""

import ast
import inspect
import threading
import textwrap
import time
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.api.endpoints import runs
from app.core import auth
from app.core.authorization import get_authorization_context
from app.db.database import get_db, get_scientific_db
from app.main import app


def test_no_route_is_a_coroutine_without_an_await():
    routes = [route for route in app.routes if isinstance(route, APIRoute)]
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
            isinstance(node, (ast.Await, ast.AsyncFor, ast.AsyncWith))
            for node in ast.walk(tree)
        ):
            continue
        violators.extend(f"{method} {route.path}" for method in sorted(route.methods or []))

    for dependency in dependencies.values():
        if not inspect.iscoroutinefunction(dependency):
            continue
        tree = ast.parse(textwrap.dedent(inspect.getsource(dependency)))
        if any(
            isinstance(node, (ast.Await, ast.AsyncFor, ast.AsyncWith))
            for node in ast.walk(tree)
        ):
            continue
        violators.append(f"dependency {dependency.__module__}.{dependency.__qualname__}")

    assert len(routes) > 80
    assert len(dependencies) > 5
    assert not violators, f"Coroutine routes or dependencies without an await: {violators}"


def test_slow_summary_route_does_not_block_health(
    monkeypatch: pytest.MonkeyPatch, principal_factory
):
    summary_started = threading.Event()

    def slow_parse_summary_columns(_columns):
        summary_started.set()
        time.sleep(1.0)
        return []

    def override_get_db():
        yield MagicMock()

    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setattr(runs, "parse_summary_columns", slow_parse_summary_columns)
    principal = principal_factory("viewer")
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_scientific_db] = override_get_db
    app.dependency_overrides[get_authorization_context] = lambda: principal

    try:
        with TestClient(app) as client:
            summary_thread = threading.Thread(
                target=client.get,
                args=("/api/runs/summary",),
                kwargs={"params": {"ids": str(uuid4())}},
            )
            summary_thread.start()
            assert summary_started.wait(timeout=1.0)
            time.sleep(0.1)

            started = time.perf_counter()
            health_response = client.get("/health")
            elapsed = time.perf_counter() - started

            summary_thread.join(timeout=2.0)
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_scientific_db, None)
        app.dependency_overrides.pop(get_authorization_context, None)

    assert not summary_thread.is_alive()
    assert health_response.status_code in {200, 503}
    assert elapsed < 0.5, f"Health check took {elapsed:.3f}s"


def test_slow_auth_dependency_does_not_block_health(monkeypatch: pytest.MonkeyPatch):
    auth_started = threading.Event()
    resolve_disabled_principal = auth._resolve_disabled_principal

    def slow_resolve_disabled_principal(db, request):
        auth_started.set()
        time.sleep(1.0)
        return resolve_disabled_principal(db, request)

    def override_get_db():
        yield MagicMock()

    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setattr(auth, "_resolve_disabled_principal", slow_resolve_disabled_principal)
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_scientific_db] = override_get_db

    try:
        with TestClient(app) as client:
            summary_thread = threading.Thread(
                target=client.get,
                args=("/api/runs/summary",),
                kwargs={"params": {"ids": str(uuid4())}},
            )
            summary_thread.start()
            assert auth_started.wait(timeout=1.0)
            time.sleep(0.1)

            started = time.perf_counter()
            health_response = client.get("/health")
            elapsed = time.perf_counter() - started

            summary_thread.join(timeout=2.0)
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_scientific_db, None)

    assert not summary_thread.is_alive()
    assert health_response.status_code in {200, 503}
    assert elapsed < 0.5, f"Health check took {elapsed:.3f}s"
