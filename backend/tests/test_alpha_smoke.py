"""Smoke-check verdicts and the board publication workflow they read."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pytest
import requests

from app.db import alpha_smoke
from app.db.alpha_smoke import Smoke, report
from scripts.synth_data.studies.definitions import STUDIES
from scripts.synth_data.studies.productivity import PRODUCTIVITY_LABEL
from tests.artifact_fixtures import _timeseries_spec
from tests.artifact_fixtures import artifact_study as artifact_study
from tests.artifact_fixtures import series_study as series_study
from tests.report_publication_fixtures import BOARD, _artifact, _pin, _place, _published
from tests.report_publication_fixtures import study as study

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
        response = self.routes[(method, path)]
        if path.endswith("/summary") and "responses" in (response.body or {}):
            return _summary_page(response, kwargs.get("params") or {})
        return response


def _summary_page(response: _Response, params: dict[str, Any]) -> _Response:
    """Read the requested responses, or the first four by position, as the API does."""
    entries = response.body["responses"]
    selected = params.get("response_ids")
    kept = [e for e in entries if e["response"]["id"] in selected] if selected else entries[:4]
    return _Response(response.status_code, {**response.body, "responses": kept})


def _run(transport: _FakeTransport) -> list:
    return Smoke(transport, BASE, 5.0, clock=transport.clock).run()


@pytest.mark.parametrize("workspace_count", [1, 2])
def test_a_healthy_deployment_passes_every_check_as_the_demo(capsys, workspace_count):
    routes = _deployment()
    if workspace_count == 2:
        routes["POST", "/api/auth/demo"] = _Response(
            200,
            {"id": "demo", "active_workspace": None, "example_workspace_id": WORKSPACE},
        )
    transport = _FakeTransport(routes)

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
    assert "docs/ops/scientific-readiness.md#pilot-plan-reactivation" in capsys.readouterr().out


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


def _demo_deployment() -> dict[tuple[str, str], _Response]:
    routes = _deployment()
    routes["GET", "/api/catalogue-status"].body["recompute"] = {
        "status": "settled",
        "pending_experiments": 0,
        "pending_cells": 0,
        "failed_cells": 0,
        "blocked_reason": None,
    }
    studies = {
        "setpoint": (
            "FP-510 methanol setpoint optimization",
            12,
            ["Product at harvest", "Max methanol", "Max DCW", "Secreted protein yield on methanol"],
        ),
        "induction": (
            "FP-101 induction temperature × IPTG DoE",
            28,
            ["Titer at harvest", "Max acetate", "Max DCW", "Soluble protein yield on glucose"],
        ),
        "feed": ("FP-310 bolus feed × temperature-shift DoE", 11, ["Titer at harvest"]),
        "campaign": (
            "FP-411 2,000 L manufacturing campaign 2026",
            24,
            ["Titer at harvest", "Final viability", "Peak VCD", "Antibody yield on glucose"],
        ),
    }
    routes["GET", "/api/experiments"] = _Response(
        200,
        {
            "experiments": [
                {"id": key, "name": name, "status": "completed"}
                for key, (name, _, _) in studies.items()
            ],
            "total": 4,
        },
    )
    study_list = routes["GET", "/api/experiments"].body
    ids = {row["name"]: row["id"] for row in study_list["experiments"]}
    for spec in STUDIES:
        key = ids.get(spec.name, spec.key)
        if spec.name not in ids:
            study_list["experiments"].append({"id": key, "name": spec.name, "status": "active"})
        routes["GET", f"/api/experiments/{key}/responses"] = _Response(
            200,
            {
                "responses": [
                    {"id": "productivity", "label": PRODUCTIVITY_LABEL, "retired_at": None}
                ]
            },
        )
        routes["GET", f"/api/experiments/{key}/matrix"] = _Response(
            200,
            {
                "responses": [{"id": "productivity", "label": PRODUCTIVITY_LABEL}],
                "rows": [
                    {
                        "membership": "home",
                        "cells": [
                            {
                                "response_id": "productivity",
                                "freshness": "current",
                                "scalar": {"outcome": "value", "unit": "g/(L·h)", "value": 0.1},
                            }
                        ],
                    }
                    for _ in spec.executed_units()
                ],
            },
        )
    study_list["total"] = len(study_list["experiments"])
    for key, (_, count, labels) in studies.items():
        definitions = [
            {"id": f"{key}-{position}", "label": label, "retired_at": None}
            for position, label in enumerate(labels)
        ]
        definitions.insert(
            3, {"id": "productivity", "label": PRODUCTIVITY_LABEL, "retired_at": None}
        )
        routes["GET", f"/api/experiments/{key}/responses"] = _Response(
            200, {"responses": definitions}
        )
        routes["GET", f"/api/experiments/{key}/summary"] = _Response(
            200,
            {
                "responses": [
                    {
                        "response": {"id": row["id"], "label": row["label"]},
                        "eligible_count": count,
                        "members": [],
                    }
                    for row in definitions
                ]
            },
        )
    title = "FP-510 methanol setpoint optimization: process review"
    routes["GET", "/api/boards"] = _Response(
        200,
        {
            "items": [{"id": "other", "title": "Another board"}, {"id": "board", "title": title}],
            "next_cursor": None,
        },
    )
    routes["GET", "/api/boards/board"] = _Response(
        200,
        {
            "board": {"record_revision": 4},
            "items": [
                {
                    "title": title,
                    "freshness": {
                        "data_state": "fresh",
                        "definition_state": "current",
                        "render_state": "supported",
                        "reasons": [],
                    },
                    "citations": [],
                }
                for title in ("Responses by treatment", "Harvest indicator", "Review notes")
            ],
        },
    )
    routes["GET", "/api/report-publications"] = _Response(
        200,
        {
            "items": [
                {
                    "title": title,
                    "edition_number": 2,
                    "board_revision": 4,
                    "source_status": {
                        "source_state": "current",
                        "definition_state": "current",
                        "evidence_state": "current",
                        "reasons": [],
                    },
                }
            ],
            "next_cursor": "older-editions",
        },
    )
    return routes


def test_demo_readiness_reports_all_stale_content_and_shortfalls(capsys, monkeypatch):
    routes = _demo_deployment()
    table, indicator, notes = routes["GET", "/api/boards/board"].body["items"]
    table["freshness"].update(data_state="stale", reasons=["result_changed"])
    indicator["freshness"]["definition_state"] = "older_version"
    notes["citations"] = [{"evidence_item_key": "responses", "state": "older"}]
    edition = routes["GET", "/api/report-publications"].body["items"][0]
    edition["source_status"]["source_state"] = "newer"
    responses = routes["GET", "/api/experiments/campaign/summary"].body["responses"]
    responses[0].update(eligible_count=0, candidate_count=24)
    responses[1].update(eligible_count=23, candidate_count=23)
    responses.pop(2)
    routes["GET", "/api/experiments/setpoint/summary"].body["responses"][1]["eligible_count"] = 11
    transport = _FakeTransport(routes)
    monkeypatch.setattr(alpha_smoke, "operator_session", lambda *_: transport)

    assert alpha_smoke.main(["--base-url", BASE]) == 0
    assert "12 of 12 checks passed" in capsys.readouterr().out
    assert alpha_smoke.main(["--base-url", BASE, "--demo-readiness"]) == 1

    failures = [line for line in capsys.readouterr().out.splitlines() if line.startswith("FAIL")]
    assert len(failures) == 8
    for expected in (
        "artifact Responses by treatment  data_state=stale (result_changed)",
        "artifact Harvest indicator  definition_state=older_version",
        "artifact Review notes  older citation: responses",
        "report FP-510 methanol setpoint optimization: process review (edition 2)  source_state=newer",
        "FP-510 methanol setpoint optimization / Max methanol  11 eligible runs, expected 12",
        "FP-411 2,000 L manufacturing campaign 2026 / Titer at harvest  0 eligible runs, expected 24",
        "FP-411 2,000 L manufacturing campaign 2026 / Final viability  23 eligible runs, expected 24",
        "FP-411 2,000 L manufacturing campaign 2026 / Peak VCD  0 eligible runs, expected 24",
    ):
        assert any(expected in failure for failure in failures)


def test_demo_readiness_passes_with_current_artifacts_latest_edition_and_counts(
    capsys, monkeypatch
):
    transport = _FakeTransport(_demo_deployment())
    monkeypatch.setattr(alpha_smoke, "operator_session", lambda *_: transport)

    assert alpha_smoke.main(["--base-url", BASE, "--demo-readiness"]) == 0

    assert "FAIL" not in capsys.readouterr().out
    editions = [sent for sent in transport.sent if sent["path"] == "/api/report-publications"]
    assert [sent["params"] for sent in editions] == [{"board_id": "board", "limit": 1}]


def test_demo_readiness_checks_productivity_on_a_nonfeatured_study(capsys, monkeypatch):
    routes = _demo_deployment()
    matrix = routes["GET", "/api/experiments/qa-fixtures/matrix"].body
    matrix["rows"][0]["cells"][0]["freshness"] = "stale"
    matrix["rows"][1]["cells"][0]["scalar"]["unit"] = "g/g"
    transport = _FakeTransport(routes)
    monkeypatch.setattr(alpha_smoke, "operator_session", lambda *_: transport)

    assert alpha_smoke.main(["--base-url", BASE, "--demo-readiness"]) == 1
    [selection] = [
        sent["params"]
        for sent in transport.sent
        if sent["path"] == "/api/experiments/qa-fixtures/matrix"
    ]
    assert selection["response_ids"] == "productivity"
    assert (
        "Sensor and range challenge fixtures  5 current cells in g/(L·h), expected 7"
        in capsys.readouterr().out
    )


@pytest.mark.integration
def test_demo_readiness_requires_a_new_edition_after_editing_a_caption(study, capsys, monkeypatch):
    routes = _demo_deployment()
    title = routes["GET", "/api/boards"].body["items"][1]["title"]
    artifact, head = _artifact(study, _timeseries_spec(study))
    items = [_pin("chart", artifact, head, caption="Titer over time")]
    _place(study, items, title=title)
    _published(study, items, title=title)
    monkeypatch.setattr(alpha_smoke, "operator_session", lambda *_: _FakeTransport(routes))

    def readiness() -> int:
        for path, params in (
            ("/api/boards", {"state": "active"}),
            (f"/api/boards/{BOARD}", {}),
            ("/api/report-publications", {"board_id": str(BOARD), "limit": 1}),
        ):
            response = study.client.get(path, params=params)
            assert response.status_code == 200, response.text
            routes["GET", path] = _Response(200, response.json())
        return alpha_smoke.main(["--base-url", BASE, "--demo-readiness"])

    assert readiness() == 0
    capsys.readouterr()
    items[0]["caption"] = "Titer over elapsed hours"
    _place(study, items, title=title)

    assert readiness() == 1
    [failure] = [line for line in capsys.readouterr().out.splitlines() if line.startswith("FAIL")]
    assert failure.endswith(
        f"report {title} (edition 1)  published board revision 3 differs from current revision 4"
    )

    _published(study, items, title=title)
    assert readiness() == 0


@pytest.mark.parametrize(
    ("status", "reason"), [("sweeping", None), ("blocked", "pilot_plan_stale")]
)
def test_demo_readiness_names_an_unfinished_system_recompute(monkeypatch, capsys, status, reason):
    routes = _demo_deployment()
    routes["GET", "/api/catalogue-status"].body["recompute"] = {
        "status": status,
        "pending_experiments": 2,
        "pending_cells": 4,
        "failed_cells": 1,
        "blocked_reason": reason,
    }
    monkeypatch.setattr(alpha_smoke, "operator_session", lambda *_: _FakeTransport(routes))

    assert alpha_smoke.main(["--base-url", BASE, "--demo-readiness"]) == 1
    [failure] = [line for line in capsys.readouterr().out.splitlines() if line.startswith("FAIL")]
    detail = f"system recompute  {status}, 2 pending experiments, 4 pending cells, 1 failed cells"
    assert failure.endswith(detail + (f" ({reason})" if reason else ""))
