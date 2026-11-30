"""Each scoped command writes its own audit row, whatever key the client reuses."""

from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import (
    COMPANY_HISTORY_ID,
    COMPANY_SCIENTIST_USER_ID,
    DEVELOPMENT_SANDBOX_ID,
)
from app.models.domain import AuditAction, AuditLog, TargetType
from tests.artifact_fixtures import (
    _async_refresh,
    _created_artifact,
    _timeseries_spec,
)
from tests.artifact_fixtures import (
    series_study as series_study,
)

pytestmark = pytest.mark.integration


def _board_audits(db):
    return db.execute(
        select(AuditLog.workspace_id, AuditLog.target_id)
        .where(AuditLog.target_type == TargetType.BOARD, AuditLog.action == AuditAction.CREATE)
        .order_by(AuditLog.id)
    ).all()


def test_a_refresh_and_its_cancel_under_one_key_each_leave_an_audit_row(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    key = f"reused-{uuid4()}"
    accepted = _async_refresh(series_study, artifact_id, key=key)
    assert accepted.status_code == 202, accepted.text
    request_id = accepted.json()["result"]["id"]
    cancelled = series_study.client.post(
        f"/api/artifact-materialization-requests/{request_id}/cancel",
        headers={"Idempotency-Key": key},
    )
    assert cancelled.status_code == 200, cancelled.text

    with Session(series_study.engine) as db:
        actions = db.scalars(
            select(AuditLog.action)
            .where(
                AuditLog.target_type == TargetType.ARTIFACT_REQUEST,
                AuditLog.target_id == request_id,
            )
            .order_by(AuditLog.id)
        ).all()
    assert actions == [AuditAction.CREATE, AuditAction.UPDATE]


def test_two_workspaces_reusing_one_key_each_audit_their_own_board(
    series_study, api_client, principal_factory
):
    key = f"shared-{uuid4()}"
    body = {"title": "Shared key", "mode": "grid"}
    sandbox = series_study.client.post("/api/boards", headers={"Idempotency-Key": key}, json=body)
    assert sandbox.status_code == 201, sandbox.text
    company_scientist = principal_factory(
        "scientist",
        id=COMPANY_SCIENTIST_USER_ID,
        display_name="Company Scientist",
        principal_type="user",
        roles=["scientist"],
        workspace_id=COMPANY_HISTORY_ID,
        workspace_slug="fictional-company-history",
        workspace_name="Fictional Company History",
    )
    company = api_client(principal=company_scientist).post(
        "/api/boards", headers={"Idempotency-Key": key}, json=body
    )
    assert company.status_code == 201, company.text
    assert "Command-Replayed" not in company.headers

    with Session(series_study.engine) as db:
        assert _board_audits(db) == [
            (DEVELOPMENT_SANDBOX_ID, sandbox.json()["result"]["id"]),
            (COMPANY_HISTORY_ID, company.json()["result"]["id"]),
        ]


def test_a_replayed_command_leaves_one_audit_row(series_study):
    key = f"replayed-{uuid4()}"
    body = {"title": "Once", "mode": "grid"}
    first = series_study.client.post("/api/boards", headers={"Idempotency-Key": key}, json=body)
    assert first.status_code == 201, first.text
    replay = series_study.client.post("/api/boards", headers={"Idempotency-Key": key}, json=body)
    assert replay.status_code == 201, replay.text
    assert replay.headers["Command-Replayed"] == "true"

    with Session(series_study.engine) as db:
        assert _board_audits(db) == [(DEVELOPMENT_SANDBOX_ID, first.json()["result"]["id"])]


def test_a_template_instantiation_audits_every_artifact_and_the_board(series_study):
    instantiated = series_study.client.post(
        "/api/templates/run-comparison:v1/instantiate",
        headers={"Idempotency-Key": str(uuid4())},
        json={
            "bindings": {
                "run_ids": [str(run_id) for run_id in series_study.run_ids],
                "metric_id": str(series_study.catalogue["metric_id"]),
                "title": "Titer review",
                "narrative": "The treatment block ran higher than the control.",
            }
        },
    )
    assert instantiated.status_code == 201, instantiated.text
    board_id = instantiated.json()["result"]["id"]
    items = series_study.client.get(f"/api/boards/{board_id}").json()["items"]

    with Session(series_study.engine) as db:
        audited = db.execute(
            select(AuditLog.target_type, AuditLog.target_id).where(
                AuditLog.action == AuditAction.CREATE,
                AuditLog.target_type.in_([TargetType.ARTIFACT, TargetType.BOARD]),
            )
        ).all()
    assert sorted(audited) == sorted(
        [(TargetType.BOARD, board_id)]
        + [(TargetType.ARTIFACT, item["artifact_id"]) for item in items]
    )
