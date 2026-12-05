"""The smoke check's verdicts against a fake deployment with a fake clock."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pytest
import requests

from app.db.alpha_smoke import Smoke, report

BASE = "http://127.0.0.1:8081"
WORKSPACE = "11111111-1111-1111-1111-111111111111"
RUNS = ["aaaaaaaa-0000-0000-0000-000000000001", "aaaaaaaa-0000-0000-0000-000000000002"]


@dataclass
class _Response:
    status_code: int
    body: Any = None

    def json(self) -> Any:
        return self.body


def _deployment() -> dict[tuple[str, str], _Response]:
    return {
        ("GET", "/"): _Response(200),
        ("GET", "/api/auth/me"): _Response(401),
        ("GET", "/api/auth/demo"): _Response(200, {"available": True}),
        ("POST", "/api/auth/demo"): _Response(
            200, {"id": "demo", "active_workspace": {"id": WORKSPACE}}
        ),
        ("GET", "/api/catalogue-status"): _Response(200, {"stale": False, "pilot_plan": "current"}),
        ("GET", "/api/artifacts"): _Response(
            200,
            {
                "items": [
                    {"id": "newer", "created_at": "2026-11-16T09:00:00Z"},
                    {"id": "lead", "created_at": "2026-11-16T08:00:00Z"},
                ],
                "next_cursor": None,
            },
        ),
        ("GET", "/api/artifacts/lead"): _Response(
            200,
            {
                "head_version": {
                    "spec": {
                        "kind": "timeseries:v1",
                        "query": {"run_ids": RUNS, "metric_ids": ["m-titer"]},
                    }
                }
            },
        ),
        ("GET", "/api/metrics"): _Response(
            200, {"metrics": [{"id": "m-od", "code": "od600"}, {"id": "m-titer", "code": "titer"}]}
        ),
        ("POST", "/api/runs/compare"): _Response(200, {"series": []}),
        ("GET", "/api/experiments"): _Response(200, {"experiments": [{"id": "study"}]}),
        ("GET", "/api/experiments/study/summary"): _Response(200, {"blocks": []}),
    }


@dataclass
class _FakeTransport:
    routes: dict[tuple[str, str], _Response]
    seconds: dict[str, float] = field(default_factory=dict)
    failing: str | None = None
    now: float = 0.0
    sent: list[dict[str, Any]] = field(default_factory=list)

    def clock(self) -> float:
        return self.now

    def request(self, method: str, url: str, **kwargs: Any) -> _Response:
        path = url.removeprefix(BASE)
        self.sent.append({"method": method, "path": path, **kwargs})
        self.now += self.seconds.get(path, 0.1)
        if path == self.failing:
            raise requests.ConnectionError("connection refused")
        return self.routes[(method, path)]


def _run(transport: _FakeTransport) -> list:
    return Smoke(transport, BASE, 5.0, clock=transport.clock).run()


def test_a_healthy_deployment_passes_every_check_as_the_demo(capsys):
    transport = _FakeTransport(_deployment())

    results = _run(transport)

    assert report(results, BASE) == 0
    assert all(result.ok for result in results)
    assert [result.name for result in results][-2:] == [
        "GET /api/experiments",
        "GET /api/experiments/{id}/summary",
    ]
    compare = next(sent for sent in transport.sent if sent["path"] == "/api/runs/compare")
    assert compare["json"]["run_ids"] == RUNS
    assert compare["json"]["metrics"] == ["titer"]
    assert compare["headers"] == {"X-Workspace-ID": WORKSPACE}
    assert "12 of 12 checks passed" in capsys.readouterr().out


def test_a_stale_pilot_plan_runs_every_check_and_exits_with_its_own_status(capsys):
    routes = _deployment()
    routes["GET", "/api/catalogue-status"] = _Response(200, {"stale": False, "pilot_plan": "stale"})

    results = _run(_FakeTransport(routes))

    assert [result.name for result in results if not result.ok] == ["pilot plan current"]
    assert results[-1].name == "GET /api/experiments/{id}/summary"
    assert report(results, BASE) == 3
    assert "Pilot plan and rate results" in capsys.readouterr().out


def test_a_stale_pilot_plan_with_another_failure_is_an_ordinary_failure(capsys):
    routes = _deployment()
    routes["GET", "/api/catalogue-status"] = _Response(200, {"stale": False, "pilot_plan": "stale"})

    results = _run(_FakeTransport(routes, seconds={"/api/runs/compare": 6.5}))

    assert report(results, BASE) == 1


@pytest.mark.parametrize("status", [{"stale": False, "pilot_plan": "none"}, {"stale": False}])
def test_no_active_plan_or_an_older_deployment_passes_the_plan_check(capsys, status):
    routes = _deployment()
    routes["GET", "/api/catalogue-status"] = _Response(200, status)

    results = _run(_FakeTransport(routes))

    assert all(result.ok for result in results)
    assert report(results, BASE) == 0


def test_a_slow_request_fails_the_run_but_the_later_checks_still_run(capsys):
    transport = _FakeTransport(_deployment(), seconds={"/api/runs/compare": 6.5})

    results = _run(transport)

    slow = [result for result in results if not result.ok]
    assert [(result.name, result.detail) for result in slow] == [
        ("POST /api/runs/compare", "over 5s")
    ]
    assert results[-1].name == "GET /api/experiments/{id}/summary"
    assert results[-1].ok
    assert report(results, BASE) == 1
    assert "FAIL   6.50s  POST /api/runs/compare  over 5s" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("route", "response", "failed", "detail"),
    [
        (
            ("GET", "/api/auth/me"),
            _Response(200, {}),
            "GET /api/auth/me signed out",
            "HTTP 200, expected 401",
        ),
        (
            ("GET", "/api/auth/demo"),
            _Response(200, {"available": False}),
            "demo available",
            "answered {'available': False}",
        ),
        (
            ("GET", "/api/artifacts"),
            _Response(200, {"items": [], "next_cursor": None}),
            "lead overlay",
            "the demo workspace has no timeseries artifact",
        ),
        (
            ("GET", "/api/experiments"),
            _Response(200, {"experiments": []}),
            "study summary",
            "the demo workspace has no study",
        ),
    ],
)
def test_a_missing_precondition_stops_the_run_with_a_named_failure(
    capsys, route, response, failed, detail
):
    routes = _deployment()
    routes[route] = response

    results = _run(_FakeTransport(routes))

    assert (results[-1].name, results[-1].ok, results[-1].detail) == (failed, False, detail)
    assert report(results, BASE) == 1


def test_an_unreachable_deployment_is_a_failure_not_a_traceback(capsys):
    results = _run(_FakeTransport(_deployment(), failing="/"))

    assert [(result.name, result.ok, result.detail) for result in results] == [
        ("GET /", False, "connection refused")
    ]
    assert report(results, BASE) == 1
