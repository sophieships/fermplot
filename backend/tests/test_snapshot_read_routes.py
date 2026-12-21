"""Route-contract guard for REPEATABLE READ snapshot isolation on ETag and channel GETs."""

from __future__ import annotations

import ast
import inspect
import textwrap
from collections.abc import Callable

import pytest
from fastapi.routing import APIRoute, iter_route_contexts

from app.api.admission import get_scientific_db
from app.main import app

pytestmark = pytest.mark.core

_SNAPSHOT_REQUIRED_CALLS = frozenset(
    {
        "versioned_etag",
        "job_etag",
        "experiment_read_headers",
        "fetch_stored_channels",
    }
)


def _uses_scientific_db_dependency(route: APIRoute) -> bool:
    pending = list(route.dependant.dependencies)
    while pending:
        dependency = pending.pop()
        if dependency.call is get_scientific_db:
            return True
        pending.extend(dependency.dependencies)
    return False


def _called_names(fn: Callable[..., object]) -> set[str]:
    visited: set[int] = set()
    names: set[str] = set()

    def walk(target: Callable[..., object]) -> None:
        target = inspect.unwrap(target)
        key = id(target)
        if key in visited:
            return
        visited.add(key)
        try:
            source = textwrap.dedent(inspect.getsource(target))
        except (OSError, TypeError):
            return
        tree = ast.parse(source)
        module_globals = getattr(target, "__globals__", {})
        target_module = getattr(target, "__module__", None)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if isinstance(node.func, ast.Name):
                name = node.func.id
                names.add(name)
                callee = module_globals.get(name)
                if callable(callee) and getattr(callee, "__module__", None) == target_module:
                    walk(callee)
            elif isinstance(node.func, ast.Attribute):
                names.add(node.func.attr)

    walk(fn)
    return names


def test_etag_and_stored_channel_get_routes_use_snapshot_isolation():
    checked: list[str] = []
    violators: list[str] = []

    for route_context in iter_route_contexts(app.routes):
        route = route_context.original_route
        if not isinstance(route, APIRoute) or "GET" not in (route_context.methods or set()):
            continue
        calls = _called_names(route.endpoint)
        matched = sorted(calls & _SNAPSHOT_REQUIRED_CALLS)
        if not matched:
            continue
        label = f"GET {route_context.path_format}"
        checked.append(label)
        uses_snapshot = _uses_scientific_db_dependency(route) or "scientific_read_session" in calls
        if not uses_snapshot:
            endpoint_name = getattr(route.endpoint, "__name__", repr(route.endpoint))
            violators.append(
                f"  - {label} ({route.endpoint.__module__}.{endpoint_name}, "
                f"calls {', '.join(matched)})"
            )

    assert len(checked) >= 15
    assert not violators, (
        "GET routes that compute versioned ETags or read stored channels must execute inside a "
        "REPEATABLE READ read-only snapshot.\n"
        "Why: under READ COMMITTED (`get_db`), concurrent writes committed between sequential "
        "queries can produce ETag/body skew or KeyError 500s when a follow-up query misses a row "
        "seen earlier.\n"
        'Use `Depends(get_scientific_db, scope="function")` from `app.api.admission` or wrap '
        "queries in `app.db.database.scientific_read_session` after authorization.\n"
        "Violating routes:\n" + "\n".join(violators)
    )
