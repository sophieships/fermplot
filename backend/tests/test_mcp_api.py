"""The adapter's reads over the real API: same science, same pages, packaged stdio server.

The adapter acts under a viewer credential a signed-in scientist minted. The draft path is
covered in ``test_mcp_workflow.py``.
"""

from __future__ import annotations

import json
import os
import select
import signal
import subprocess
from uuid import UUID, uuid4

import anyio
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.main import app
from app.mcp.tools import TOOL_NAMES
from tests.mcp_fixtures import (
    BACKEND,
    adapter_environment,
    adapter_over,
    body,
    call,
    grant_suite_password,
    live_api,
    refusal,
    settings_for,
    sign_in,
    stdio_session,
)
from tests.scientific_query_fixtures import _seed_metrics, _seed_runs

pytestmark = pytest.mark.integration

HUMAN = {"X-Workspace-ID": str(DEVELOPMENT_SANDBOX_ID)}
INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-11-25",
        "capabilities": {},
        "clientInfo": {"name": "make-smoke", "version": "0"},
    },
}
INITIALIZED = {"jsonrpc": "2.0", "method": "notifications/initialized"}
CAPABILITIES_CALL = {
    "jsonrpc": "2.0",
    "id": 2,
    "method": "tools/call",
    "params": {"name": "get_capabilities", "arguments": {}},
}


class Workbench:
    """One seeded sandbox study, the human client that authored it and the adapter."""

    def __init__(self, human, engine, run_ids, metric_ids, experiment_id, secret):
        self.client = human
        self.engine = engine
        self.run_ids = run_ids
        self.metric_ids = metric_ids
        self.experiment_id = experiment_id
        self.secret = secret
        self.settings = settings_for("http://testserver", DEVELOPMENT_SANDBOX_ID)
        self.server = adapter_over(TestClient(app), self.settings, secret)

    def series_query(self, **overrides):
        return {
            "kind": "series",
            "series_representation": "acquisition-v1",
            "run_ids": [str(run_id) for run_id in self.run_ids],
            "metric_ids": [str(metric_id) for metric_id in self.metric_ids],
            **overrides,
        }


@pytest.fixture
def workbench(guarded_database, monkeypatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "jwt")
    monkeypatch.setenv("JWT_SECRET", "mcp-read-suite-secret-of-sufficient-length")
    monkeypatch.setenv("FEATURE_PLANNING_ENABLED", "true")
    monkeypatch.setenv("FEATURE_RESPONSES_ENABLED", "true")
    monkeypatch.setenv("FEATURE_AGENT_ACCESS_ENABLED", "true")
    engine = create_engine(guarded_database.database_url)
    with Session(engine) as db:
        seed_development(db)
        grant_suite_password(db)
        db.commit()
    try:
        with TestClient(app, headers=HUMAN) as human:
            sign_in(human)
            created = human.post(
                "/api/experiments",
                headers={"Idempotency-Key": str(uuid4())},
                json={"name": "Adapter study", "experiment_type": "optimization"},
            )
            assert created.status_code == 201, created.text
            experiment_id = UUID(created.json()["result"]["id"])
            with Session(engine) as db:
                metrics = _seed_metrics(db, 2)
                runs = _seed_runs(db, experiment_id, metrics, count=2, points=6)
                metric_ids = [metric.id for metric in metrics]
                run_ids = [run.id for run in runs]
                db.commit()
            minted = human.post(
                "/api/api-tokens",
                headers={"Idempotency-Key": f"mint-{uuid4()}"},
                json={
                    "name": "read-only agent",
                    "scopes": ["data:read", "experiments:read"],
                    "role_ceiling": "viewer",
                    "resource_mode": "workspace",
                },
            )
            assert minted.status_code == 201, minted.text
            yield Workbench(
                human, engine, run_ids, metric_ids, experiment_id, minted.json()["secret"]
            )
    finally:
        engine.dispose()


def test_query_science_returns_exactly_what_the_api_returns(workbench):
    query = workbench.series_query(point_budget=4)
    direct = workbench.client.post("/api/scientific-queries", json=query)
    assert direct.status_code == 200, direct.text

    result = body(call(workbench.server, "query_science", {"query": query}))

    assert result == direct.json()
    assert result["kind"] == "series"
    assert result["discovered_series"] == 4
    assert result["retained_point_count"] == 16
    assert {series["run_id"] for series in result["series"]} == {
        str(run_id) for run_id in workbench.run_ids
    }
    assert all(series["values"][0] == 1.0 for series in result["series"])


def test_query_science_estimates_without_extracting_observations(workbench):
    query = workbench.series_query()
    direct = workbench.client.post("/api/scientific-queries/estimate", json=query)
    assert direct.status_code == 200, direct.text

    result = body(call(workbench.server, "query_science", {"query": query, "estimate_only": True}))

    assert result == direct.json()
    assert result["admissible"] is True
    assert result["series"] == {
        "runs": 2,
        "metrics": 2,
        "discovered_series": 4,
        "eligible_observations": 24,
        "eligible_observations_over_ceiling": False,
        "point_budget": 1000,
        "projected_retained_points": 24,
    }


def test_a_refused_query_carries_the_api_refusals(workbench):
    query = workbench.series_query(point_budget=3)
    direct = workbench.client.post("/api/scientific-queries", json=query)
    assert direct.status_code == 422, direct.text

    refused = refusal(call(workbench.server, "query_science", {"query": query}))

    assert refused["code"] == "scientific_query_refused"
    assert refused["status"] == 422
    assert refused["detail"] == direct.json()["detail"]
    assert refused["detail"]["refusals"] == [
        {"limit": "series_point_budget", "requested": 3, "allowed": 2000}
    ]
    assert refused["repair"].startswith("Narrow the selection")


def test_find_runs_and_find_experiments_return_the_api_pages(workbench):
    ids = [str(run_id) for run_id in workbench.run_ids]
    direct_runs = workbench.client.get("/api/runs", params={"ids": ids, "limit": 25, "offset": 0})
    direct_experiments = workbench.client.get(
        "/api/experiments", params={"search": "Adapter", "limit": 25, "offset": 0}
    )

    runs = body(call(workbench.server, "find_runs", {"search": {"run_ids": ids}}))
    experiments = body(
        call(workbench.server, "find_experiments", {"search": {"search": "Adapter"}})
    )

    assert runs == direct_runs.json()
    assert runs["total"] == 2
    assert {run["id"] for run in runs["runs"]} == set(ids)
    assert all(run["experiment_id"] == str(workbench.experiment_id) for run in runs["runs"])
    assert experiments == direct_experiments.json()
    assert [experiment["id"] for experiment in experiments["experiments"]] == [
        str(workbench.experiment_id)
    ]
    assert experiments["experiments"][0]["run_count"] == 2


def test_get_capabilities_projects_the_live_api_discovery(workbench):
    direct = TestClient(app).get(
        "/api/capabilities",
        headers={
            "Authorization": f"Bearer {workbench.secret}",
            "X-Workspace-ID": str(DEVELOPMENT_SANDBOX_ID),
        },
    )

    result = body(call(workbench.server, "get_capabilities", {}))

    assert result["capabilities"] == direct.json()
    assert result["capabilities"]["workspace_id"] == str(DEVELOPMENT_SANDBOX_ID)
    assert result["adapter"]["workspace_id"] == str(DEVELOPMENT_SANDBOX_ID)
    assert result["restriction"].startswith("Whole-workspace credential with a viewer")
    assert result["capabilities"]["delegated"]["role_ceiling"] == "viewer"


def test_the_packaged_stdio_server_reads_the_same_science_from_a_live_api(workbench):
    query = workbench.series_query(point_budget=4)
    direct_query = workbench.client.post("/api/scientific-queries", json=query).json()
    direct_runs = workbench.client.get(
        "/api/runs",
        params={"experiment_id": str(workbench.experiment_id), "limit": 25, "offset": 0},
    ).json()

    async def scenario(origin):
        settings = settings_for(origin, DEVELOPMENT_SANDBOX_ID)
        async with stdio_session(settings, workbench.secret) as session:
            init = session.initialize_result
            tools = await session.list_tools()
            queried = await session.call_tool("query_science", {"query": query})
            runs = await session.call_tool(
                "find_runs", {"search": {"experiment_id": str(workbench.experiment_id)}}
            )
            unknown = await session.call_tool("publish_board", {})
            return init, tools, queried, runs, unknown

    with live_api(app) as origin:
        init, tools, queried, runs, unknown = anyio.run(scenario, origin)

    assert init.server_info.name == "fermplot-local-mcp"
    assert {tool.name for tool in tools.tools} == set(TOOL_NAMES)
    assert body(queried) == direct_query
    assert body(runs) == direct_runs
    assert runs.structured_content["total"] == 2
    assert unknown.is_error and "Unknown tool" in unknown.content[0].text


def _send(process: subprocess.Popen, message: dict) -> None:
    process.stdin.write(json.dumps(message).encode() + b"\n")
    process.stdin.flush()


def _stdout_line(process: subprocess.Popen, timeout: float) -> bytes:
    ready, _, _ = select.select([process.stdout], [], [], timeout)
    assert ready, f"no stdout line within {timeout}s; stderr so far is read after exit"
    return process.stdout.readline()


def test_make_mcp_serve_speaks_json_rpc_from_the_first_stdout_byte(workbench):
    """A host launches the documented target; make and the dependency sync stay off stdout."""
    # A host is not a sub-make: GNU make prints directory lines to stdout when MAKELEVEL is set.
    host_environment = {
        name: value
        for name, value in os.environ.items()
        if name not in {"MAKELEVEL", "MAKEFLAGS", "MFLAGS"}
    }
    with live_api(app) as origin:
        settings = settings_for(origin, DEVELOPMENT_SANDBOX_ID)
        process = subprocess.Popen(
            ["make", "mcp-serve"],
            cwd=BACKEND.parent,
            env={**host_environment, **adapter_environment(settings, workbench.secret)},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        try:
            _send(process, INITIALIZE)
            first = _stdout_line(process, timeout=180)
            _send(process, INITIALIZED)
            _send(process, CAPABILITIES_CALL)
            second = _stdout_line(process, timeout=60)
            process.stdin.close()
            process.wait(timeout=30)
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
            stderr = process.stderr.read().decode()

    assert first.startswith(b"{"), (first, stderr)
    initialized = json.loads(first)
    assert initialized["id"] == 1
    assert initialized["result"]["serverInfo"]["name"] == "fermplot-local-mcp"
    assert initialized["result"]["protocolVersion"] == "2025-11-25"
    answered = json.loads(second)
    assert answered["id"] == 2
    content = answered["result"]["structuredContent"]
    assert content["adapter"]["workspace_id"] == str(DEVELOPMENT_SANDBOX_ID)
    assert content["capabilities"]["delegated"]["role_ceiling"] == "viewer"
    assert process.returncode == 0, stderr
