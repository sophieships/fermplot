"""Shared planning command setup and authored request helpers."""

import json
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from app.core.digests import sha256_hex
from app.core.rate_limit import limiter
from app.core.study_limits import CONTEXT_BYTES, MANIFEST_BYTES
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID, membership_id
from app.models.domain import (
    AuditLog,
    CommandReceipt,
    Experiment,
    ExperimentChange,
    ExperimentCompletionSnapshot,
    Role,
    Run,
    RunEvent,
    WorkspaceMembership,
)
from app.services.experiment_context import encoded_context


@pytest.fixture
def planning(guarded_database, monkeypatch, api_client, principal_factory):
    limiter.reset()
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.delenv("COMMAND_LOCK_TIMEOUT_MS", raising=False)
    monkeypatch.delenv("COMMAND_STATEMENT_TIMEOUT_MS", raising=False)
    engine = create_engine(guarded_database.database_url)
    with Session(engine) as db:
        seed_development(db)
        db.commit()
    actor = principal_factory(
        "scientist",
        id=DEVELOPER_USER_ID,
        display_name="Developer",
        principal_type="user",
        roles=["scientist"],
        workspace_id=DEVELOPMENT_SANDBOX_ID,
        workspace_slug="development-sandbox",
        workspace_name="Sandbox",
    )
    try:
        yield api_client(principal=actor), engine, actor
    finally:
        engine.dispose()
        limiter.reset()


def _create(client, *, key="planning-create-01", **fields):
    return client.post(
        "/api/experiments",
        headers={"Idempotency-Key": key},
        json={
            "name": "pH screen",
            "experiment_type": "optimization",
            **fields,
        },
    )


def _counts(engine):
    with Session(engine) as db:
        return tuple(
            db.query(model).count()
            for model in (Experiment, ExperimentChange, CommandReceipt, AuditLog)
        )


def _design_edit(client, experiment_id, path, body, *, key=None, etag=None):
    if etag is None:
        etag = client.get(f"/api/experiments/{experiment_id}").headers["ETag"]
    return client.put(
        f"/api/experiments/{experiment_id}/{path}",
        headers={"Idempotency-Key": key or str(uuid4()), "If-Match": etag},
        json=body,
    )


def _design_seed(client):
    experiment_id = _create(client).json()["result"]["id"]
    factor = _design_edit(
        client,
        experiment_id,
        "factors",
        {
            "factors": [
                {"name": "pH", "kind": "numeric", "dimensionless": True, "position": 1},
                {"name": "Feed", "kind": "categorical", "levels": ["A", "B"], "position": 2},
            ]
        },
    )
    assert factor.status_code == 200, factor.text
    units = _design_edit(
        client,
        experiment_id,
        "design-units",
        {
            "units": [
                {"label": "Control", "sample_role": "control", "position": 1, "placement": "A1"},
                {
                    "label": "Treatment",
                    "sample_role": "treatment",
                    "position": 2,
                    "placement": "A2",
                },
            ]
        },
    )
    assert units.status_code == 200, units.text
    factor_read = client.get(f"/api/experiments/{experiment_id}/factors")
    unit_read = client.get(f"/api/experiments/{experiment_id}/design-units")
    assert factor_read.status_code == unit_read.status_code == 200
    return experiment_id, factor_read.json()["factors"], unit_read.json()["units"]


def _execution_rows(engine, *, statuses=("completed",), experiment_id=None):

    identifiers = [uuid4() for _ in statuses]
    with Session(engine) as db:
        db.add_all(
            [
                Run(
                    id=identifier,
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    experiment_id=experiment_id,
                    name=f"Execution {index}",
                    status=status,
                    data_revision=7,
                )
                for index, (identifier, status) in enumerate(
                    zip(identifiers, statuses, strict=True)
                )
            ]
        )
        db.flush()
        db.add(
            RunEvent(
                run_id=identifiers[0],
                event_type="harvest",
                event_ts_utc=datetime(2026, 9, 1, tzinfo=timezone.utc),
            )
        )
        db.commit()
    return [str(identifier) for identifier in identifiers]


def _binding_command(client, experiment_id, body, *, key=None, etag=None):
    if etag is None:
        etag = client.get(f"/api/experiments/{experiment_id}").headers["ETag"]
    return client.post(
        f"/api/experiments/{experiment_id}/runs",
        json=body,
        headers={"Idempotency-Key": key or str(uuid4()), "If-Match": etag},
    )


def _unassign_command(client, experiment_id, run_id, *, reason="Wrong execution"):
    etag = client.get(f"/api/experiments/{experiment_id}").headers["ETag"]
    return client.post(
        f"/api/experiments/{experiment_id}/runs/{run_id}/unassign",
        json={"reason": reason},
        headers={"Idempotency-Key": str(uuid4()), "If-Match": etag},
    )


def _transition(client, experiment_id, body, *, key=None, etag=None):
    if etag is None:
        etag = client.get(f"/api/experiments/{experiment_id}").headers["ETag"]
    payload = (
        {**body, "change_reason": "cleanup"}
        if body.get("action") in {"archive", "restore", "reopen"} and "change_reason" not in body
        else body
    )
    return client.post(
        f"/api/experiments/{experiment_id}/transitions",
        json=payload,
        headers={"Idempotency-Key": key or str(uuid4()), "If-Match": etag},
    )


def replace_completion_manifest(snapshot, manifest):
    """Set historical response evidence and the digest the historical writer would use."""
    snapshot.response_manifest = manifest
    snapshot.digest = sha256_hex(
        encoded_context(
            {
                "conclusion": snapshot.conclusion,
                "reason": snapshot.reason,
                "context": snapshot.context_snapshot,
                "response_manifest": manifest,
            },
            maximum=CONTEXT_BYTES + MANIFEST_BYTES,
        )
    )
    return snapshot.digest


def use_unavailable_completion_for_historical_fixture(guarded_database):
    """Populate the disposable snapshot with a version 1 manifest."""
    owner = create_engine(guarded_database.migration_database_url)
    try:
        with Session(owner) as db, db.begin():
            table = "experiment_completion_snapshots"
            trigger = "trg_completion_snapshots_immutable"
            db.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER {trigger}"))
            snapshot = db.scalars(select(ExperimentCompletionSnapshot)).one()
            replace_completion_manifest(
                snapshot,
                {"schema_version": 1, "availability": "responses_unavailable", "responses": []},
            )
            db.flush()
            db.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER {trigger}"))
    finally:
        owner.dispose()


def complete_retained_study(study) -> str:
    """Complete the experiment through its API and return the snapshot detail path."""
    started = _transition(study.client, study.experiment_id, {"action": "start"})
    assert started.status_code == 200, started.text
    completed = _transition(
        study.client,
        study.experiment_id,
        {
            "action": "complete",
            "conclusion": "Reviewed the results.",
            "acknowledge_incomplete": True,
            "reason": "Reviewed the retained response.",
        },
    )
    assert completed.status_code == 200, completed.text
    path = f"/api/experiments/{study.experiment_id}/completion-snapshots"
    listed = study.client.get(path)
    assert listed.status_code == 200, listed.text
    [snapshot] = listed.json()["snapshots"]
    return f"{path}/{snapshot['id']}"


def _planning_role(engine, actor, role):
    actor.active_workspace.role = role
    with Session(engine) as db:
        db.query(WorkspaceMembership).filter(
            WorkspaceMembership.id == membership_id(DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID)
        ).update({"role_id": db.query(Role.id).filter(Role.name == role).scalar()})
        db.commit()


def _move_request(client, moves, *, revisions=None, key=None):
    if revisions is None:
        parents = {
            value
            for item in moves
            for value in (item["experiment_id"], item["expected_home_experiment_id"])
            if value is not None
        }
        revisions = {
            value: client.get(f"/api/experiments/{value}").json()["record_revision"]
            for value in parents
        }
    body = {"reason": "Correct study membership", "moves": moves, "expected_revisions": revisions}
    response = client.post(
        "/api/experiments/move-runs",
        json=body,
        headers={"Idempotency-Key": key or str(uuid4())},
    )
    return response, body


def _duplicate_command(client, source, body, *, key=None, etag=None):
    if etag is None:
        etag = client.get(f"/api/experiments/{source}").headers["ETag"]
    return client.post(
        f"/api/experiments/{source}/duplicate",
        json=body,
        headers={"Idempotency-Key": key or str(uuid4()), "If-Match": etag},
    )


def _destination_upload(
    client, experiment_id, unit_id, *, key=None, etag=None, content=None, **data
):

    if etag is None:
        etag = client.get(f"/api/experiments/{experiment_id}").headers["ETag"]
    return client.post(
        "/api/upload",
        headers={"Idempotency-Key": key or str(uuid4()), "If-Match": etag},
        data={
            "destination": json.dumps({"experiment_id": experiment_id, "unit_id": unit_id}),
            "timezone": "UTC",
            **data,
        },
        files={"file": ("planned.csv", content or b"Time (h),OD 600\n0,0.1\n1,0.2\n", "text/csv")},
    )


def _destination_fixture(planning, monkeypatch, tmp_path):

    client, engine, actor = planning
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    experiment_id, _, units = _design_seed(client)
    return client, engine, actor, experiment_id, units[0]["id"]


def plan_treatment_cohort(client, run_ids, levels):
    response = _create(client)
    assert response.status_code == 201, response.text
    experiment = response.json()["result"]["id"]
    edits = {
        "factors": {
            "factors": [
                {"name": "Setpoint", "kind": "numeric", "position": 1, "dimensionless": True}
            ]
        },
        "design-units": {
            "units": [
                {
                    "label": f"Unit {i}",
                    "position": i,
                    "block_label": f"Week {i}",
                    "sample_role": "treatment",
                }
                for i in range(1, len(run_ids) + 1)
            ]
        },
    }
    for path, body in edits.items():
        response = _design_edit(client, experiment, path, body)
        assert response.status_code == 200, response.text
    [factor] = client.get(f"/api/experiments/{experiment}/factors").json()["factors"]
    units = client.get(f"/api/experiments/{experiment}/design-units").json()["units"]
    response = _design_edit(
        client,
        experiment,
        "conditions",
        {
            "assignments": [
                {
                    "unit_id": unit["id"],
                    "factor_id": factor["id"],
                    "kind": "planned",
                    "value_numeric": level,
                }
                for unit, level in zip(units, levels, strict=True)
            ]
        },
    )
    assert response.status_code == 200, response.text
    response = _binding_command(
        client,
        experiment,
        {
            "bindings": [
                {"unit_id": unit["id"], "run_id": run_id}
                for unit, run_id in zip(units, run_ids, strict=True)
            ]
        },
    )
    assert response.status_code == 200, response.text
    return experiment, factor, units


def _planner_experiment(client, names=("A", "B")):
    experiment = _create(client, key=str(uuid4())).json()["result"]["id"]
    saved = _design_edit(
        client,
        experiment,
        "factors",
        {
            "factors": [
                {"name": name, "kind": "numeric", "dimensionless": True, "position": index}
                for index, name in enumerate(names, start=1)
            ]
        },
    )
    assert saved.status_code == 200, saved.text
    return experiment


def _planner_request(client, experiment_id, **overrides):
    factors = client.get(f"/api/experiments/{experiment_id}/factors").json()["factors"]
    return {
        "factors": [{"factor_id": item["id"], "low": "2", "high": "10"} for item in factors],
        "term": [factors[0]["id"]],
        "count": 4,
        "capacity": 6,
        "reserve": 2,
        "noise": 1,
        "effect": 2,
        **overrides,
    }


def _sizing_request(client, experiment_id, **overrides):
    preview = _planner_request(client, experiment_id)
    return {
        "factors": preview["factors"],
        "term": preview["term"],
        "model": "two_factor_interactions",
        "analysis_scale": "raw",
        "noise": [1, 1.25],
        "goal": {"kind": "detection", "change": 2},
        "target": 0.8,
        "capacity": 19,
        "reserve": 2,
        **overrides,
    }


def _mixed_preview(client, names=("X",)):
    experiment = _planner_experiment(client, names)
    category = {
        "name": "Label",
        "kind": "categorical",
        "position": len(names) + 1,
        "levels": ["1", "10", "01"],
    }
    saved = _design_edit(client, experiment, "factors", {"factors": [category]})
    assert saved.status_code == 200, saved.text
    body = _planner_request(
        client, experiment, count=12, capacity=14, model="two_factor_interactions", contrast_size=2
    )
    del body["effect"]
    identity = body["factors"].pop()["factor_id"]
    body["categorical"] = {"factor_id": identity, "levels": ["10", "01", "1"], "pair": ["01", "1"]}
    body["term"].append(identity)
    return experiment, body


def _planner_preview(client, experiment_id, request, *, key=None):
    path = f"/api/experiments/{experiment_id}/design-proposals"
    result = client.post(path + "/preview", json=request)
    assert result.status_code == 200, result.text
    preview = result.json()
    proposals = {item["key"]: item for item in preview["proposals"]}
    if key is None:
        key = next(iter(proposals))
    assert key in proposals, f"Requested {key}, preview offered {list(proposals)}"
    proposal = proposals[key]
    headers = {"If-Match": result.headers["ETag"], "Idempotency-Key": str(uuid4())}
    body = {
        "request": request,
        "key": proposal["key"],
        "digest": preview["digest"],
        "reason": "Estimate the planned contrast",
    }
    return path + "/apply", headers, body, proposal


def _sizing_preview(client, experiment_id, request, policy="any_one_loss"):
    path = f"/api/experiments/{experiment_id}/design-proposals"
    result = client.post(path + "/sizing", json=request)
    assert result.status_code == 200, result.text
    read = result.json()
    headers = {"If-Match": result.headers["ETag"], "Idempotency-Key": str(uuid4())}
    body = {
        "request": request,
        "policy": policy,
        "digest": read[policy]["digest"],
        "reason": "Meet the target at every residual SD",
    }
    return path + "/apply", headers, body, read
