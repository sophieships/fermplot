"""The adapter's reads over the real API: same science, same pages, packaged stdio server.

Where delegated dispatch is importable the adapter acts under a credential the human
session minted; on the candidate without it, the agent's client resolves to a
dependency-overridden scientist and the placeholder secret is ignored. The draft path is
covered in ``test_mcp_workflow.py``.
"""

from __future__ import annotations

from importlib.util import find_spec
from uuid import UUID, uuid4

import anyio
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core import capabilities
from app.core.auth import require_auth
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID
from app.main import app
from app.schemas.auth import Principal, WorkspaceAccess
from tests.mcp_fixtures import (
    PLACEHOLDER_SECRET,
    adapter_over,
    body,
    call,
    live_api,
    refusal,
    settings_for,
    stdio_session,
)
from tests.test_scientific_queries import _seed_metrics, _seed_runs

pytestmark = pytest.mark.integration

DELEGATED_DISPATCH = find_spec("app.core.delegated_policy") is not None
HUMAN = {"X-Dev-Persona": "developer", "X-Workspace-ID": str(DEVELOPMENT_SANDBOX_ID)}


class Workbench:
    """One seeded sandbox study, the human client that authored it and the adapter."""

    def __init__(self, human, engine, run_ids, metric_ids, experiment_id, secret):
        self.client = human
        self.engine = engine
        self.run_ids = run_ids
        self.metric_ids = metric_ids
        self.experiment_id = experiment_id
        self.secret = secret
        self.settings = settings_for("http://testserver", DEVELOPMENT_SANDBOX_ID, secret)
        self.server = adapter_over(TestClient(app), self.settings)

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
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    monkeypatch.setenv("FEATURE_PLANNING_ENABLED", "true")
    monkeypatch.setenv("FEATURE_RESPONSES_ENABLED", "true")
    monkeypatch.setattr(
        capabilities, "IMPLEMENTED_CAPABILITIES", frozenset({"planning", "responses"})
    )
    engine = create_engine(guarded_database.database_url)
    actor = Principal(
        id=DEVELOPER_USER_ID,
        display_name="Developer",
        principal_type="user",
        roles=["scientist"],
        active_workspace=WorkspaceAccess(
            id=DEVELOPMENT_SANDBOX_ID, slug="development-sandbox", name="Sandbox", role="scientist"
        ),
    )
    with Session(engine) as db:
        seed_development(db)
        db.commit()
    if not DELEGATED_DISPATCH:
        app.dependency_overrides[require_auth] = lambda: actor
    try:
        with TestClient(app, headers=HUMAN) as human:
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
            secret = PLACEHOLDER_SECRET
            if DELEGATED_DISPATCH:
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
                secret = minted.json()["secret"]
            yield Workbench(human, engine, run_ids, metric_ids, experiment_id, secret)
    finally:
        app.dependency_overrides.clear()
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
    if DELEGATED_DISPATCH:
        assert result["restriction"].startswith("Whole-workspace credential with a viewer")
    else:
        assert result["restriction"] == (
            "The API did not report a delegated ceiling for this credential."
        )


def test_the_packaged_stdio_server_reads_the_same_science_from_a_live_api(workbench):
    query = workbench.series_query(point_budget=4)
    direct_query = workbench.client.post("/api/scientific-queries", json=query).json()
    direct_runs = workbench.client.get(
        "/api/runs", params={"experiment_id": str(workbench.experiment_id), "limit": 25, "offset": 0}
    ).json()

    async def scenario(origin):
        settings = settings_for(origin, DEVELOPMENT_SANDBOX_ID, workbench.secret)
        async with stdio_session(settings) as session:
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
    assert len(tools.tools) == 8
    assert body(queried) == direct_query
    assert body(runs) == direct_runs
    assert runs.structured_content["total"] == 2
    assert unknown.is_error and "Unknown tool" in unknown.content[0].text
