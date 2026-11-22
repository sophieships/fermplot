"""A delegated credential drafts a study while it is planned, and nothing after that."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.delegated_inventory import ALLOWED_OPERATIONS
from app.db.seeds.workspaces import (
    COMPANY_HISTORY_ID,
    DEVELOPER_USER_ID,
    DEVELOPMENT_SANDBOX_ID,
)
from app.main import app
from app.models.domain import (
    CommandReceipt,
    ConditionAssignment,
    Experiment,
    ExperimentDesignUnit,
    ExperimentResponseDefinition,
    FactorDefinition,
    WorkspaceMembership,
)

from tests.database_synchronization import wait_for_lock_waiters
from tests.delegated_fixtures import (
    ADMIN,
    FIRST_RUN,
    HUMAN,
    METRIC,
    TECHNICIAN_USER_ID,
    _bearer,
    _mint,
    _sign_in,
    delegated as delegated,
)

pytestmark = [pytest.mark.integration, pytest.mark.core]

DRAFTER = ["experiments:read", "experiments:draft"]
FOREIGN_STUDY = UUID("00000000-0000-0000-0000-0000000005e9")


@pytest.fixture
def drafting(delegated, monkeypatch):
    """Enable planning and responses and mint a scientist-ceiling drafting credential."""
    monkeypatch.setenv("FEATURE_PLANNING_ENABLED", "true")
    monkeypatch.setenv("FEATURE_RESPONSES_ENABLED", "true")
    client, engine = delegated
    secret, payload = _mint(client, scopes=DRAFTER, role_ceiling="scientist")
    return client, engine, _bearer(secret), UUID(payload["credential"]["id"])


def _factors() -> dict:
    return {"factors": [{"name": "pH", "kind": "numeric", "dimensionless": True, "position": 1}]}


def _units() -> dict:
    return {"units": [{"label": "Control", "sample_role": "control", "position": 1}]}


def _responses() -> dict:
    return {
        "responses": [
            {
                "label": "Titer",
                "position": 1,
                "is_primary": True,
                "spec": {
                    "input": {"metric_id": str(METRIC), "source_kind": "measurements"},
                    "calculation": {"method": "max:v1"},
                    "output": {"unit_id": None, "dimensionless": True},
                },
            }
        ]
    }


def _conditions(unit_id: str, factor_id: str) -> dict:
    return {
        "assignments": [
            {"unit_id": unit_id, "factor_id": factor_id, "kind": "planned", "value_numeric": "7.0"}
        ]
    }


def _keyed(headers: dict, etag: str | None = None) -> dict:
    keyed = {**headers, "Idempotency-Key": str(uuid4())}
    return keyed if etag is None else {**keyed, "If-Match": etag}


def _create(client, headers: dict):
    return client.post(
        "/api/experiments",
        headers=_keyed(headers),
        json={"name": "Feed screen", "experiment_type": "optimization"},
    )


def _put(client, headers: dict, study: str, part: str, body: dict, etag: str):
    return client.put(
        f"/api/experiments/{study}/{part}", headers=_keyed(headers, etag), json=body
    )


def _etag(client, study: str) -> str:
    return client.get(f"/api/experiments/{study}", headers=HUMAN).headers["ETag"]


def _start(client, study: str):
    return client.post(
        f"/api/experiments/{study}/transitions",
        headers=_keyed(HUMAN, _etag(client, study)),
        json={"action": "start"},
    )


def _study_state(engine, study: str) -> tuple[str, int]:
    with Session(engine) as db:
        row = db.get(Experiment, UUID(study))
        return row.status, row.record_revision


def _design_counts(engine, study: str) -> tuple[int, ...]:
    with Session(engine) as db:
        return tuple(
            db.query(model).filter(model.experiment_id == UUID(study)).count()
            for model in (
                FactorDefinition,
                ExperimentDesignUnit,
                ConditionAssignment,
                ExperimentResponseDefinition,
            )
        )


def _drafted(client, agent: dict) -> tuple[str, str, str]:
    """Draft a study with one factor and one unit; return it with the unit and factor ids."""
    created = _create(client, agent)
    study = created.json()["result"]["id"]
    factors = _put(client, agent, study, "factors", _factors(), created.headers["ETag"])
    units = _put(client, agent, study, "design-units", _units(), factors.headers["ETag"])
    assert units.status_code == 200, units.text
    unit = client.get(f"/api/experiments/{study}/design-units", headers=HUMAN).json()["units"]
    factor = client.get(f"/api/experiments/{study}/factors", headers=HUMAN).json()["factors"]
    return study, unit[0]["id"], factor[0]["id"]


DRAFT_BODIES = {
    "factors": lambda unit, factor: {
        "factors": [{"name": "Feed", "kind": "categorical", "levels": ["A", "B"], "position": 2}]
    },
    "design-units": lambda unit, factor: {
        "units": [{"label": "Treatment", "sample_role": "treatment", "position": 2}]
    },
    "conditions": _conditions,
    "responses": lambda unit, factor: _responses(),
}
OPENED_STUDY_EDITS = sorted(
    operation.rsplit("/", 1)[1]
    for operation, allowance in ALLOWED_OPERATIONS.items()
    if "experiments:draft" in allowance.scopes and "{experiment_id}" in operation
)


def test_a_drafting_credential_drafts_a_whole_planned_study(drafting):
    client, engine, agent, credential_id = drafting

    created = _create(client, agent)
    assert created.status_code == 201, created.text
    study = created.json()["result"]["id"]
    factors = _put(client, agent, study, "factors", _factors(), created.headers["ETag"])
    assert factors.status_code == 200, factors.text
    units = _put(client, agent, study, "design-units", _units(), factors.headers["ETag"])
    assert units.status_code == 200, units.text
    factor = client.get(f"/api/experiments/{study}/factors", headers=agent)
    unit = client.get(f"/api/experiments/{study}/design-units", headers=agent)
    assert factor.status_code == unit.status_code == 200
    conditions = _put(
        client,
        agent,
        study,
        "conditions",
        _conditions(unit.json()["units"][0]["id"], factor.json()["factors"][0]["id"]),
        units.headers["ETag"],
    )
    assert conditions.status_code == 200, conditions.text
    responses = _put(client, agent, study, "responses", _responses(), conditions.headers["ETag"])
    assert responses.status_code == 200, responses.text

    assigned = client.get(f"/api/experiments/{study}/conditions", headers=agent)
    defined = client.get(f"/api/experiments/{study}/responses", headers=agent)
    assert assigned.json()["assignments"][0]["value_numeric"].startswith("7.0")
    assert [row["label"] for row in defined.json()["responses"]] == ["Titer"]
    assert _study_state(engine, study)[0] == "planned"
    assert _design_counts(engine, study) == (1, 1, 1, 1)
    with Session(engine) as db:
        recorded = (
            db.query(CommandReceipt.operation, CommandReceipt.delegated_credential_id)
            .filter(CommandReceipt.experiment_id == UUID(study))
            .all()
        )
    assert len(recorded) == 5
    assert {credential for _, credential in recorded} == {credential_id}


def test_study_activity_names_the_credential_behind_each_delegated_change(drafting):
    client, _, agent, credential_id = drafting
    created = _create(client, agent)
    study = created.json()["result"]["id"]
    drafted = _put(client, agent, study, "factors", _factors(), created.headers["ETag"])
    renamed = client.patch(
        f"/api/experiments/{study}",
        headers=_keyed(HUMAN, drafted.headers["ETag"]),
        json={"name": "Reviewed screen"},
    )
    assert drafted.status_code == renamed.status_code == 200, renamed.text

    activity = client.get(f"/api/experiments/{study}/activity", headers=HUMAN)

    assert activity.status_code == 200, activity.text
    credential = {"id": str(credential_id), "name": "local agent"}
    assert [
        (change["operation"], change["actor"], change["delegated_credential"])
        for change in activity.json()["changes"]
    ] == [
        ("experiment.update", "Developer", None),
        ("experiment.factors.edit", "Developer", credential),
        ("experiment.create", "Developer", credential),
    ]


def test_another_workspace_never_reads_the_credential_name(drafting):
    client, _, _, _ = drafting
    agent, _ = _mint(client, name="sandbox-only drafter", scopes=DRAFTER, role_ceiling="scientist")
    study = _create(client, _bearer(agent)).json()["result"]["id"]
    _sign_in(client, ADMIN)

    own = client.get(f"/api/experiments/{study}/activity", headers=HUMAN)
    foreign = client.get(
        f"/api/experiments/{study}/activity",
        headers={"X-Workspace-ID": str(COMPANY_HISTORY_ID)},
    )

    assert own.status_code == 200, own.text
    assert own.json()["changes"][0]["delegated_credential"]["name"] == "sandbox-only drafter"
    assert foreign.status_code == 404
    assert "sandbox-only drafter" not in foreign.text


def test_a_delegated_draft_is_owned_by_the_credential_holder(drafting):
    client, engine, agent, _ = drafting
    with Session(engine) as db:
        owners = [
            db.query(WorkspaceMembership.id)
            .filter(
                WorkspaceMembership.workspace_id == DEVELOPMENT_SANDBOX_ID,
                WorkspaceMembership.user_id == member,
            )
            .scalar()
            for member in (TECHNICIAN_USER_ID, DEVELOPER_USER_ID)
        ]

    refused = [
        client.post(
            "/api/experiments",
            headers=_keyed(agent),
            json={
                "name": "Assigned draft",
                "experiment_type": "optimization",
                "owner_membership_id": str(owner),
            },
        )
        for owner in owners
    ]
    created = _create(client, agent)

    assert None not in owners
    for answered in refused:
        assert answered.status_code == 403, answered.text
        assert answered.json()["detail"] == {"code": "delegated_study_owner_fixed"}
        assert answered.headers["Cache-Control"] == "private, no-store"
    assert created.status_code == 201, created.text
    with Session(engine) as db:
        assert db.query(Experiment).filter(Experiment.name == "Assigned draft").count() == 0
        owner = db.get(Experiment, UUID(created.json()["result"]["id"])).owner_membership_id
        holder = db.get(WorkspaceMembership, owner)
    assert holder.user_id == DEVELOPER_USER_ID
    assert holder.workspace_id == DEVELOPMENT_SANDBOX_ID


def test_a_delegated_draft_may_name_its_predecessor(drafting):
    client, engine, agent, _ = drafting
    earlier = _create(client, agent).json()["result"]["id"]

    followed = client.post(
        "/api/experiments",
        headers=_keyed(agent),
        json={"name": "Follow-up", "experiment_type": "optimization", "predecessor_id": earlier},
    )

    assert followed.status_code == 201, followed.text
    with Session(engine) as db:
        study = db.get(Experiment, UUID(followed.json()["result"]["id"]))
    assert study.predecessor_id == UUID(earlier)


def test_a_session_write_names_no_credential_on_its_receipt(drafting):
    client, engine, _, _ = drafting

    created = _create(client, HUMAN)

    assert created.status_code == 201, created.text
    with Session(engine) as db:
        receipt = (
            db.query(CommandReceipt)
            .filter(CommandReceipt.experiment_id == UUID(created.json()["result"]["id"]))
            .one()
        )
    assert receipt.delegated_credential_id is None


def test_every_opened_study_edit_has_a_draft_body():
    assert OPENED_STUDY_EDITS == sorted(DRAFT_BODIES)


@pytest.mark.parametrize("part", sorted(DRAFT_BODIES))
def test_a_drafting_credential_cannot_edit_a_started_study(drafting, part):
    client, engine, agent, _ = drafting
    study, unit, factor = _drafted(client, agent)
    body = DRAFT_BODIES[part](unit, factor)
    assert _start(client, study).status_code == 200
    before = _study_state(engine, study)

    refused = _put(client, agent, study, part, body, _etag(client, study))
    stale = _put(client, agent, study, part, body, '"stale"')

    for answered in (refused, stale):
        assert answered.status_code == 403, answered.text
        assert answered.json()["detail"] == {"code": "delegated_study_not_planned"}
        assert answered.headers["Cache-Control"] == "private, no-store"
    assert before[0] == "active"
    assert _study_state(engine, study) == before
    assert _design_counts(engine, study) == (1, 1, 0, 0)


@pytest.mark.parametrize("part", sorted(DRAFT_BODIES))
def test_the_same_edit_passes_while_the_study_is_planned(drafting, part):
    client, engine, agent, _ = drafting
    study, unit, factor = _drafted(client, agent)

    edited = _put(client, agent, study, part, DRAFT_BODIES[part](unit, factor), _etag(client, study))

    assert edited.status_code == 200, edited.text
    assert _study_state(engine, study)[0] == "planned"
    assert sum(_design_counts(engine, study)) == 3


def test_the_holder_still_edits_the_started_study_in_a_session(drafting):
    client, engine, agent, _ = drafting
    study = _create(client, agent).json()["result"]["id"]
    assert _start(client, study).status_code == 200

    edited = _put(client, HUMAN, study, "factors", _factors(), _etag(client, study))

    assert edited.status_code == 200, edited.text
    assert _design_counts(engine, study) == (1, 0, 0, 0)


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("post", "transitions", {"action": "start"}),
        ("patch", "", {"name": "Renamed"}),
        ("post", "duplicate", {}),
        ("post", "runs", {"bindings": [{"run_id": str(FIRST_RUN), "unit": {}}]}),
        ("post", f"runs/{FIRST_RUN}/unassign", {"reason": "Correction"}),
        ("post", "reference-runs", {"run_id": str(FIRST_RUN)}),
        ("post", "responses/preview", {}),
        ("post", "responses/recompute", {}),
        ("post", "responses/refresh", {}),
    ],
)
def test_a_drafting_credential_cannot_move_a_study_forward(drafting, method, path, body):
    client, engine, agent, _ = drafting
    study = _create(client, agent).json()["result"]["id"]
    before = _study_state(engine, study)

    refused = getattr(client, method)(
        f"/api/experiments/{study}/{path}".rstrip("/"),
        headers=_keyed(agent, _etag(client, study)),
        json=body,
    )

    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == {"code": "delegated_route_denied"}
    assert _study_state(engine, study) == before


def test_a_credential_without_the_draft_scope_drafts_nothing(drafting):
    client, engine, agent, _ = drafting
    study = _create(client, agent).json()["result"]["id"]
    reader, _ = _mint(client, scopes=["experiments:read"], role_ceiling="scientist")
    before = _study_state(engine, study)

    created = _create(client, _bearer(reader))
    edited = _put(client, _bearer(reader), study, "factors", _factors(), _etag(client, study))
    read = client.get(f"/api/experiments/{study}/factors", headers=_bearer(reader))

    for answered in (created, edited):
        assert answered.status_code == 403, answered.text
        assert answered.json()["detail"] == {"code": "delegated_scope_denied"}
    assert read.status_code == 200
    assert _study_state(engine, study) == before
    with Session(engine) as db:
        assert db.query(Experiment).filter(Experiment.name == "Feed screen").count() == 1


def test_a_draft_only_credential_writes_but_does_not_read_the_design(drafting):
    client, _, _, _ = drafting
    blind, _ = _mint(client, scopes=["experiments:draft"], role_ceiling="scientist")

    created = _create(client, _bearer(blind))
    study = created.json()["result"]["id"]
    edited = _put(client, _bearer(blind), study, "factors", _factors(), created.headers["ETag"])
    read = client.get(f"/api/experiments/{study}/factors", headers=_bearer(blind))

    assert created.status_code == 201, created.text
    assert edited.status_code == 200, edited.text
    assert read.status_code == 403
    assert read.json()["detail"] == {"code": "delegated_scope_denied"}


def test_the_draft_scope_is_not_minted_below_a_scientist_ceiling(drafting):
    client, _, _, _ = drafting

    refused = client.post(
        "/api/api-tokens",
        headers=_keyed(HUMAN),
        json={
            "name": "under-ceiling agent",
            "scopes": DRAFTER,
            "role_ceiling": "technician",
            "resource_mode": "workspace",
        },
    )

    assert refused.status_code == 422
    assert refused.json()["detail"] == {"code": "invalid_credential_request"}


def test_a_study_in_another_workspace_is_not_found(drafting):
    client, engine, agent, _ = drafting
    with Session(engine) as db:
        db.add(Experiment(id=FOREIGN_STUDY, workspace_id=COMPANY_HISTORY_ID, name="Elsewhere"))
        db.commit()
    study, unit, factor = _drafted(client, agent)
    etag = _etag(client, study)

    answers = [
        client.get(f"/api/experiments/{FOREIGN_STUDY}/{part}", headers=agent)
        for part in sorted(DRAFT_BODIES)
    ] + [
        _put(client, agent, str(FOREIGN_STUDY), part, DRAFT_BODIES[part](unit, factor), etag)
        for part in sorted(DRAFT_BODIES)
    ]

    for answered in answers:
        assert answered.status_code == 404, answered.text
        assert answered.json()["detail"] != {"code": "delegated_study_not_planned"}
    assert _design_counts(engine, str(FOREIGN_STUDY)) == (0, 0, 0, 0)


@pytest.mark.parametrize("first", ["transition", "edit"])
def test_a_transition_and_a_delegated_edit_are_ordered_by_the_study_row(drafting, first):
    """Whichever request takes the row second sees what the first one committed."""
    client, engine, agent, _ = drafting
    study = _create(client, agent).json()["result"]["id"]
    etag = _etag(client, study)
    session = "; ".join(f"{name}={value}" for name, value in client.cookies.items())

    def start():
        with TestClient(app) as person:
            return person.post(
                f"/api/experiments/{study}/transitions",
                headers={**_keyed(HUMAN, etag), "Cookie": session},
                json={"action": "start"},
            )

    def edit():
        with TestClient(app) as bearer:
            return _put(bearer, agent, study, "factors", _factors(), etag)

    requests = {"transition": start, "edit": edit}
    second = "edit" if first == "transition" else "transition"
    with Session(engine) as blocker, ThreadPoolExecutor(max_workers=2) as pool:
        blocker.execute(
            text("SELECT id FROM experiments WHERE id = :id FOR UPDATE"), {"id": study}
        )
        try:
            pending = {first: pool.submit(requests[first])}
            wait_for_lock_waiters(blocker, minimum_waiters=1)
            pending[second] = pool.submit(requests[second])
            wait_for_lock_waiters(blocker, minimum_waiters=2)
            assert not any(future.done() for future in pending.values())
        finally:
            blocker.rollback()
        moved = pending["transition"].result(timeout=20)
        edited = pending["edit"].result(timeout=20)

    status = _study_state(engine, study)[0]
    if edited.status_code == 200:
        assert moved.status_code == 412, moved.text
        assert status == "planned"
        assert _design_counts(engine, study) == (1, 0, 0, 0)
    else:
        assert edited.status_code == 403, edited.text
        assert edited.json()["detail"] == {"code": "delegated_study_not_planned"}
        assert moved.status_code == 200, moved.text
        assert status == "active"
        assert _design_counts(engine, study) == (0, 0, 0, 0)
