"""An agent drafts a planned study through MCP alone, on PostgreSQL.

The credential holds only ``experiments:read`` and ``experiments:draft`` with a
``scientist`` ceiling; the metric is the one a scientist hands the agent.
"""

from __future__ import annotations

from uuid import UUID, uuid4

import httpx2 as httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.rate_limit import limiter
from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID
from app.main import app
from app.mcp.journal import CommandJournal
from app.models.domain import CommandReceipt, Experiment, MeasurementType, WorkspaceMembership
from tests.balance_response_fixtures import balance_spec
from tests.delegated_fixtures import HUMAN, METRIC, METRIC_UNIT, _mint
from tests.delegated_fixtures import delegated as delegated
from tests.mcp_fixtures import (
    APP_ORIGIN_URL,
    adapter_over,
    body,
    call,
    lose_first_response,
    refusal,
    settings_for,
)

pytestmark = pytest.mark.integration

FACTORS = [
    {"name": "pH", "kind": "numeric", "dimensionless": True, "position": 1},
    {"name": "Feed", "kind": "categorical", "levels": ["A", "B"], "position": 2},
]
UNITS = [{"label": "Control", "sample_role": "control", "position": 1}]
RESPONSE = {
    "label": "Titer",
    "position": 1,
    "is_primary": True,
    "spec": {
        "input": {"metric_id": str(METRIC), "source_kind": "measurements"},
        "calculation": {"method": "max:v1"},
        "output": {"unit_id": str(METRIC_UNIT), "dimensionless": False},
    },
}


class Studio:
    """The scientist's signed-in client and the adapter's own recorded client."""

    def __init__(self, human, engine, credential_id: UUID, secret: str):
        self.human = human
        self.engine = engine
        self.credential_id = credential_id
        self.secret = secret
        self.journal = CommandJournal()
        self.requests: list[httpx.Request] = []
        agent_http = TestClient(app)
        agent_http.event_hooks = {"request": [self.requests.append], "response": []}
        self.agent_http = agent_http
        settings = settings_for("http://testserver", DEVELOPMENT_SANDBOX_ID)
        self.server = adapter_over(agent_http, settings, secret, self.journal)

    def call(self, name: str, arguments: dict):
        return call(self.server, name, arguments)

    def create(self, key: str = "draft-study") -> dict:
        study = {"name": "Feed screen", "experiment_type": "optimization"}
        return body(self.call("create_draft_study", {"study": study, "draft_key": key}))

    def edit(self, tool: str, field: str, study: dict, items: list, key: str | None = None):
        return self.call(
            tool,
            {
                "experiment_id": study["experiment_id"],
                "record_revision": study["record_revision"],
                "batch": {field: items},
                "draft_key": key or f"draft-{uuid4()}",
            },
        )

    def design(self, study: dict, part: str) -> dict:
        search = {"experiment_id": study["experiment_id"], "part": part}
        return body(self.call("find_study_design", {"search": search}))

    def holder(self) -> UUID:
        with Session(self.engine) as db:
            return (
                db.query(WorkspaceMembership.id)
                .filter(
                    WorkspaceMembership.workspace_id == DEVELOPMENT_SANDBOX_ID,
                    WorkspaceMembership.user_id == DEVELOPER_USER_ID,
                )
                .scalar()
            )

    def receipts(self, study: dict) -> list[tuple[str, UUID | None]]:
        with Session(self.engine) as db:
            return (
                db.query(CommandReceipt.operation, CommandReceipt.delegated_credential_id)
                .filter(CommandReceipt.experiment_id == UUID(study["experiment_id"]))
                .all()
            )

    def start(self, study: dict) -> None:
        path = f"/api/experiments/{study['experiment_id']}"
        etag = self.human.get(path, headers=HUMAN).headers["ETag"]
        started = self.human.post(
            f"{path}/transitions",
            headers={**HUMAN, "Idempotency-Key": str(uuid4()), "If-Match": etag},
            json={"action": "start"},
        )
        assert started.status_code == 200, started.text


@pytest.fixture
def studio(delegated, monkeypatch):
    """Enable planning and responses and hand the adapter a scientist drafting credential."""
    monkeypatch.setenv("FEATURE_PLANNING_ENABLED", "true")
    monkeypatch.setenv("FEATURE_RESPONSES_ENABLED", "true")
    monkeypatch.setattr(limiter, "enabled", False)
    client, engine = delegated
    secret, payload = _mint(
        client, scopes=["experiments:read", "experiments:draft"], role_ceiling="scientist"
    )
    return Studio(client, engine, UUID(payload["credential"]["id"]), secret)


def test_find_study_design_lists_balance_availability_through_the_api(studio):
    created = studio.create()
    scalar = body(studio.edit("edit_study_responses", "responses", created, [RESPONSE]))
    before = studio.design(scalar, "responses")["responses"][0]
    with Session(studio.engine) as db:
        metric = db.scalar(select(MeasurementType.id).where(MeasurementType.code == "glucose"))
    stored = body(
        studio.edit(
            "edit_study_responses",
            "responses",
            scalar,
            [
                {
                    "label": "Net formation",
                    "position": 2,
                    "spec": balance_spec("net_formation:v1", concentration=metric),
                }
            ],
        )
    )
    [current, balance] = studio.design(stored, "responses")["responses"]
    assert current == before
    assert balance["active_spec"]["spec"]["calculation"]["method"] == "net_formation:v1"
    assert balance["active_spec"]["inputs"] == [
        {"input_key": "concentration", "metric_id": str(metric)}
    ]


def test_an_agent_drafts_a_whole_planned_study_through_mcp_alone(studio):
    created = studio.create()
    factors = body(studio.edit("edit_study_factors", "factors", created, FACTORS))
    units = body(studio.edit("edit_study_design_units", "units", factors, UNITS))
    ph, feed = studio.design(units, "factors")["factors"]
    (unit,) = studio.design(units, "design-units")["units"]
    assignments = [
        {"unit_id": unit["id"], "factor_id": ph["id"], "kind": "planned", "value_numeric": "7.0"},
        {
            "unit_id": unit["id"],
            "factor_id": feed["id"],
            "kind": "planned",
            "value_categorical": "A",
        },
    ]
    conditions = body(studio.edit("edit_study_conditions", "assignments", units, assignments))
    responses = body(studio.edit("edit_study_responses", "responses", conditions, [RESPONSE]))
    renamed = body(
        studio.edit(
            "edit_study_factors", "factors", responses, [{"id": feed["id"], "name": "Feed type"}]
        )
    )

    study_id = created["experiment_id"]
    assert created["human_link"] == f"{APP_ORIGIN_URL}/experiments/{study_id}"
    revisions = [
        int(step["record_revision"])
        for step in (created, factors, units, conditions, responses, renamed)
    ]
    assert revisions == sorted(set(revisions))
    patched = studio.design(renamed, "factors")["factors"][1]["active_version"]
    assert (patched["name"], patched["kind"], patched["levels"]) == (
        "Feed type",
        "categorical",
        ["A", "B"],
    )
    recorded = studio.design(renamed, "conditions")["assignments"]
    assert sorted(row["factor_id"] for row in recorded) == sorted([ph["id"], feed["id"]])
    assert [row["label"] for row in studio.design(renamed, "responses")["responses"]] == ["Titer"]
    holder = studio.holder()
    with Session(studio.engine) as db:
        study = db.get(Experiment, UUID(study_id))
        assert (study.status, study.owner_membership_id) == ("planned", holder)
        assert study.record_revision == int(renamed["record_revision"])
    receipts = studio.receipts(created)
    assert len(receipts) == 6
    assert {credential for _, credential in receipts} == {studio.credential_id}
    assert all("cookie" not in request.headers for request in studio.requests)


def test_a_lost_study_edit_is_recovered_with_no_second_change(studio):
    created = studio.create()
    path = f"/api/experiments/{created['experiment_id']}/factors"
    lose_first_response(studio.agent_http, path, "PUT")

    lost = refusal(studio.edit("edit_study_factors", "factors", created, FACTORS, "draft-lost"))
    pending = studio.journal.get("draft-lost").status
    recovered = body(studio.call("get_operation", {"operation_id": "draft-lost"}))

    assert (lost["code"], pending) == ("response_lost", "submitted")
    assert (recovered["status"], recovered["operation"]) == ("committed", "experiment.factors.edit")
    assert (recovered["recovered"], recovered["replayed"], recovered["attempts"]) == (True, True, 2)
    first, replay = [r for r in studio.requests if r.method == "PUT" and r.url.path == path]
    assert first.content == replay.content
    assert first.headers["If-Match"] == replay.headers["If-Match"]
    assert [op for op, _ in studio.receipts(created)].count("experiment.factors.edit") == 1
    assert len(studio.design(recovered, "factors")["factors"]) == 2
    with Session(studio.engine) as db:
        current = db.get(Experiment, UUID(created["experiment_id"])).record_revision
    assert current == int(recovered["record_revision"])


def test_a_stale_revision_and_a_started_study_refuse_the_edit(studio):
    created = studio.create()
    factors = body(studio.edit("edit_study_factors", "factors", created, FACTORS))

    stale = refusal(studio.edit("edit_study_design_units", "units", created, UNITS))
    studio.start(factors)
    with Session(studio.engine) as db:
        started = db.get(Experiment, UUID(created["experiment_id"])).record_revision
    current = {**factors, "record_revision": str(started)}
    after_start = refusal(studio.edit("edit_study_design_units", "units", current, UNITS))

    assert (stale["code"], stale["status"]) == ("precondition_failed", 412)
    assert stale["detail"]["current_record_revision"] == factors["record_revision"]
    assert "find_study_design" in stale["repair"]
    assert (after_start["code"], after_start["status"]) == ("delegated_study_not_planned", 403)
    assert after_start["repair"]
    assert studio.design(current, "design-units")["units"] == []


def test_a_drafted_study_that_names_an_owner_is_refused_and_creates_nothing(studio):
    study = {
        "name": "Feed screen",
        "experiment_type": "optimization",
        "owner_membership_id": str(studio.holder()),
    }

    refused = refusal(studio.call("create_draft_study", {"study": study, "draft_key": "draft-own"}))

    assert (refused["code"], refused["status"]) == ("delegated_study_owner_fixed", 403)
    assert "omit owner_membership_id" in refused["repair"]
    with Session(studio.engine) as db:
        assert db.query(Experiment).filter(Experiment.name == "Feed screen").count() == 0
