"""An agent drafts artifacts and a grid board through MCP alone, on PostgreSQL.

The credential holds only ``artifacts:read`` and ``artifacts:draft``; the run, metric,
study and response identities are the ones a scientist hands the agent.
"""

from __future__ import annotations

from uuid import uuid4

import httpx2 as httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.rate_limit import limiter
from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID
from app.main import app
from app.mcp.journal import CommandJournal
from app.models.domain import Artifact, Board, BoardItem
from app.schemas.auth import Principal, WorkspaceAccess
from app.services.scientific_admission import PREPARATION_MINUTE_LIMITS
from tests.artifact_fixtures import (
    _kpi_spec,
    _markdown_spec,
    _table_spec,
    _timeseries_spec,
    build_study,
    prepare_artifact_study,
    seed_series_catalogue,
)
from tests.mcp_fixtures import (
    APP_ORIGIN_URL,
    adapter_over,
    body,
    call,
    grant_suite_password,
    lose_first_response,
    refusal,
    settings_for,
    sign_in,
)

pytestmark = pytest.mark.integration

HUMAN = {"X-Workspace-ID": str(DEVELOPMENT_SANDBOX_ID)}
SIX_RUNS = tuple((1.0 + run, 3.0 + run, 5.0 + run) for run in range(6))


class Drafting:
    """The scientist's signed-in client and the adapter's own recorded client."""

    def __init__(self, human, engine, catalogue, tmp_path):
        self.human = human
        self.engine = engine
        self.catalogue = catalogue
        self.tmp_path = tmp_path
        self.requests: list[httpx.Request] = []
        self.agent_http = TestClient(app)
        self.agent_http.event_hooks = {"request": [self.requests.append], "response": []}

    def study(self, run_values):
        actor = Principal(
            id=DEVELOPER_USER_ID,
            display_name="Developer",
            principal_type="user",
            roles=["scientist"],
            active_workspace=WorkspaceAccess(
                id=DEVELOPMENT_SANDBOX_ID,
                slug="development-sandbox",
                name="Sandbox",
                role="scientist",
            ),
        )
        built = build_study(
            self.human, self.engine, actor, self.catalogue, self.tmp_path, run_values
        )
        return prepare_artifact_study(built, self.tmp_path)

    def adapter(self, journal: CommandJournal | None = None):
        minted = self.human.post(
            "/api/api-tokens",
            headers={"Idempotency-Key": f"mint-{uuid4()}"},
            json={
                "name": "drafting agent",
                "scopes": ["artifacts:read", "artifacts:draft"],
                "role_ceiling": "technician",
                "resource_mode": "workspace",
            },
        )
        assert minted.status_code == 201, minted.text
        settings = settings_for("http://testserver", DEVELOPMENT_SANDBOX_ID)
        return adapter_over(self.agent_http, settings, minted.json()["secret"], journal)

    def submissions(self, path: str) -> list[httpx.Request]:
        return [r for r in self.requests if r.method == "POST" and r.url.path == path]

    def rows(self) -> tuple[int, int, int]:
        with Session(self.engine) as db:
            return (
                db.query(Artifact).count(),
                db.query(Board).count(),
                db.query(BoardItem).count(),
            )


@pytest.fixture
def drafting(guarded_database, monkeypatch, tmp_path):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "jwt")
    monkeypatch.setenv("JWT_SECRET", "mcp-drafting-suite-secret-of-sufficient-length")
    monkeypatch.setenv("FEATURE_PLANNING_ENABLED", "true")
    monkeypatch.setenv("FEATURE_RESPONSES_ENABLED", "true")
    monkeypatch.setenv("FEATURE_ARTIFACTS_ENABLED", "true")
    monkeypatch.setenv("FEATURE_AGENT_ACCESS_ENABLED", "true")
    # Building a six-run study and drafting five artifacts spend more than the data minute.
    monkeypatch.setattr(limiter, "enabled", False)
    engine = create_engine(guarded_database.database_url)
    catalogue = seed_series_catalogue(engine)
    with Session(engine) as db:
        grant_suite_password(db)
        db.commit()
    try:
        with TestClient(app, headers=HUMAN) as human:
            sign_in(human)
            yield Drafting(human, engine, catalogue, tmp_path)
    finally:
        engine.dispose()


def _delegated_by_the_scientist(attribution: dict) -> bool:
    return attribution == {
        **attribution,
        "principal_id": str(DEVELOPER_USER_ID),
        "principal_type": "user",
        "credential_kind": "delegated",
    }


def _draft(server, spec: dict, key: str) -> dict:
    drafted = body(call(server, "create_draft_artifact", {"spec": spec, "draft_key": key}))
    assert drafted["status"] == "committed"
    assert drafted["head_materialization_id"] is not None
    return drafted


def _kpi(drafted: dict) -> tuple[float, list[float]]:
    payload = drafted["artifact"]["head_materialization"]["payload"]
    return payload["value"], sorted(item["value"] for item in payload["contributors"])


def test_an_agent_drafts_a_grid_board_of_six_runs_through_mcp_alone(drafting):
    study = drafting.study(SIX_RUNS)
    server = drafting.adapter()
    overlay_spec = _timeseries_spec(study)

    preview = body(call(server, "preview_artifact", {"spec": overlay_spec}))
    overlay = _draft(server, overlay_spec, "draft-overlay")
    mean = _draft(server, _kpi_spec(study, title="Mean titer"), "draft-kpi-mean")
    peak = _draft(
        server, _kpi_spec(study, title="Highest titer", statistic="maximum"), "draft-kpi-peak"
    )
    table = _draft(server, _table_spec(study), "draft-table")
    cited = overlay["head_materialization_id"]
    narrative = _draft(server, _markdown_spec(cited), "draft-narrative")
    board = {
        "title": "Six-run titer review",
        "mode": "grid",
        "items": [
            {
                "item_key": "overlay",
                "artifact_id": overlay["artifact_id"],
                "layout": {"column_span": 12, "row_span": 2},
            },
            {"item_key": "mean", "artifact_id": mean["artifact_id"], "layout": {"column_span": 6}},
            {"item_key": "peak", "artifact_id": peak["artifact_id"], "layout": {"column_span": 6}},
            {"item_key": "table", "artifact_id": table["artifact_id"]},
            {
                "item_key": "narrative",
                "artifact_id": narrative["artifact_id"],
                "citations": [{"evidence_item_key": "overlay", "materialization_id": cited}],
            },
        ],
    }
    drafted = body(call(server, "create_draft_board", {"board": board, "draft_key": "draft-board"}))

    assert preview["payload"]["retained_point_count"] == 18
    assert overlay["artifact"]["head_materialization"]["payload"] == preview["payload"]
    run_means = [3.0, 4.0, 5.0, 6.0, 7.0, 8.0]
    assert _kpi(mean) == (5.5, run_means)
    assert _kpi(peak) == (8.0, run_means)
    board_id = drafted["board_id"]
    assert drafted["human_link"] == f"{APP_ORIGIN_URL}/boards/{board_id}"
    human_view = drafting.human.get(f"/api/boards/{board_id}")
    assert human_view.status_code == 200
    assert human_view.json() == drafted["board"]
    assert drafted["board"]["board"]["mode"] == "grid"
    assert _delegated_by_the_scientist(drafted["board"]["board"]["creator"])
    items = drafted["board"]["items"]
    assert [(item["item_key"], item["kind"]) for item in items] == [
        ("overlay", "timeseries:v1"),
        ("mean", "kpi:v1"),
        ("peak", "kpi:v1"),
        ("table", "response_table:v1"),
        ("narrative", "markdown:v1"),
    ]
    assert [item["layout"]["column_span"] for item in items] == [12, 6, 6, 12, 12]
    assert all(_delegated_by_the_scientist(item["author"]) for item in items)
    (citation,) = items[4]["citations"]
    assert citation["state"] == "current"
    assert drafting.rows() == (5, 1, 5)


def test_a_lost_artifact_create_is_recovered_without_a_second_artifact(drafting):
    journal = CommandJournal()
    server = drafting.adapter(journal)
    lose_first_response(drafting.agent_http, "/api/artifacts")
    arguments = {"spec": _markdown_spec(), "draft_key": "draft-lost-artifact"}

    lost = refusal(call(server, "create_draft_artifact", arguments))
    pending = journal.get("draft-lost-artifact").status
    recovered = body(call(server, "get_operation", {"operation_id": "draft-lost-artifact"}))

    assert (lost["code"], pending, drafting.rows()[0]) == ("response_lost", "submitted", 1)
    assert (recovered["status"], recovered["operation"]) == ("committed", "artifacts.create")
    assert (recovered["recovered"], recovered["replayed"], recovered["attempts"]) == (True, True, 2)
    assert _delegated_by_the_scientist(recovered["artifact"]["artifact"]["creator"])
    first, replay = drafting.submissions("/api/artifacts")
    assert first.content == replay.content
    assert first.headers["Idempotency-Key"] == replay.headers["Idempotency-Key"]
    assert drafting.rows()[0] == 1


def test_a_throttled_repeat_of_a_committed_draft_stays_recoverable(drafting, monkeypatch):
    journal = CommandJournal()
    server = drafting.adapter(journal)
    lose_first_response(drafting.agent_http, "/api/artifacts")
    key = "draft-throttled"

    lost = refusal(
        call(server, "create_draft_artifact", {"spec": _markdown_spec(), "draft_key": key})
    )
    with monkeypatch.context() as throttled:
        throttled.setitem(PREPARATION_MINUTE_LIMITS, "principal", 0)
        refused = refusal(call(server, "get_operation", {"operation_id": key}))
    pending = journal.get(key).status
    recovered = body(call(server, "get_operation", {"operation_id": key}))

    assert lost["code"] == "response_lost"
    assert (refused["status"], refused["code"]) == (429, "preparation_rate_exceeded")
    assert (refused["operation_id"], pending) == (key, "submitted")
    assert (recovered["status"], recovered["recovered"], recovered["replayed"]) == (
        "committed",
        True,
        True,
    )
    assert recovered["attempts"] == 3
    assert len(drafting.submissions("/api/artifacts")) == 3
    assert drafting.rows()[0] == 1


def test_a_lost_board_create_is_recovered_without_a_second_board(drafting):
    journal = CommandJournal()
    server = drafting.adapter(journal)
    notes = _draft(server, _markdown_spec(), "draft-notes")
    lose_first_response(drafting.agent_http, "/api/boards")
    board = {
        "title": "Notes",
        "mode": "document",
        "items": [{"item_key": "notes", "artifact_id": notes["artifact_id"]}],
    }
    arguments = {"board": board, "draft_key": "draft-lost-board"}

    lost = refusal(call(server, "create_draft_board", arguments))
    pending = journal.get("draft-lost-board").status
    recovered = body(call(server, "get_operation", {"operation_id": "draft-lost-board"}))

    assert (lost["code"], pending, drafting.rows()) == ("response_lost", "submitted", (1, 1, 1))
    assert (recovered["status"], recovered["operation"]) == ("committed", "boards.create")
    assert (recovered["recovered"], recovered["replayed"], recovered["attempts"]) == (True, True, 2)
    assert recovered["human_link"] == f"{APP_ORIGIN_URL}/boards/{recovered['board_id']}"
    assert drafting.human.get(f"/api/boards/{recovered['board_id']}").status_code == 200
    first, replay = drafting.submissions("/api/boards")
    assert first.content == replay.content
    assert first.headers["Idempotency-Key"] == replay.headers["Idempotency-Key"]
    assert drafting.rows() == (1, 1, 1)
