"""Shared planning command setup and authored request helpers."""

import json
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from app.api.endpoints import upload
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
from tests.migration_fixtures import before_effects_artifact_pins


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
    return client.post(
        f"/api/experiments/{experiment_id}/transitions",
        json=body,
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


def use_v2_completions_for_historical_fixture(guarded_database):
    """Replace current completions with v2 evidence in the disposable history fixture."""
    owner = create_engine(guarded_database.migration_database_url)
    try:
        with before_effects_artifact_pins(guarded_database), Session(owner) as db, db.begin():
            db.execute(text("TRUNCATE experiment_effects_captures CASCADE"))
            db.execute(
                text("""
                ALTER TABLE experiment_completion_snapshots
                DISABLE TRIGGER trg_completion_snapshots_immutable
            """)
            )
            snapshots = db.scalars(select(ExperimentCompletionSnapshot))
            for snapshot in snapshots:
                if snapshot.response_manifest["schema_version"] == 3:
                    manifest = dict(snapshot.response_manifest, schema_version=2)
                    del manifest["effects"]
                    replace_completion_manifest(snapshot, manifest)
            db.flush()
            db.execute(
                text("""
                ALTER TABLE experiment_completion_snapshots
                ENABLE TRIGGER trg_completion_snapshots_immutable
            """)
            )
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
    monkeypatch.setattr(upload, "UPLOAD_STORAGE_DIR", tmp_path)
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    experiment_id, _, units = _design_seed(client)
    return client, engine, actor, experiment_id, units[0]["id"]
