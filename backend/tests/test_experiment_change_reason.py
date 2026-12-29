"""Mandatory change_reason enforcement and audit persistence for experiments, plans, and responses."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import AuditLog, ExperimentChange
from tests.planning_fixtures import (
    _binding_command,
    _create,
    _execution_rows,
    _planning_role,
)
from tests.planning_fixtures import planning as planning
from tests.response_fixtures import _spec
from tests.response_fixtures import responses as responses

pytestmark = [pytest.mark.integration]


def _headers(client, experiment_id: str) -> dict[str, str]:
    etag = client.get(f"/api/experiments/{experiment_id}").headers["ETag"]
    return {"Idempotency-Key": str(uuid4()), "If-Match": etag}


def _latest_audit_for_experiment(engine, experiment_id: str) -> AuditLog:
    with Session(engine) as db:
        change = db.scalar(
            select(ExperimentChange)
            .where(ExperimentChange.experiment_id == UUID(experiment_id))
            .order_by(ExperimentChange.record_revision.desc())
            .limit(1)
        )
        assert change is not None
        return db.get_one(AuditLog, change.audit_log_id)


def test_experiment_create_succeeds_without_change_reason_and_patch_enforces_it(planning):
    client, engine, _ = planning
    created = _create(client)
    assert created.status_code == 201, created.text
    experiment_id = created.json()["result"]["id"]

    create_audit = _latest_audit_for_experiment(engine, experiment_id)
    assert create_audit.change_reason is None
    assert create_audit.change_reason_note is None

    path = f"/api/experiments/{experiment_id}"
    for invalid_body in (
        {"name": "Missing reason"},
        {"change_reason": "correction"},
        {"name": "Other without note", "change_reason": "other"},
        {"name": "Other blank note", "change_reason": "other", "change_reason_note": "   "},
    ):
        rejected = client.patch(path, headers=_headers(client, experiment_id), json=invalid_body)
        assert rejected.status_code == 422, (invalid_body, rejected.text)

    updated = client.patch(
        path,
        headers=_headers(client, experiment_id),
        json={"name": "Corrected study", "change_reason": "correction"},
    )
    assert updated.status_code == 200, updated.text
    patch_audit = _latest_audit_for_experiment(engine, experiment_id)
    assert patch_audit.change_reason == "correction"
    assert patch_audit.change_reason_note is None

    updated_other = client.patch(
        path,
        headers=_headers(client, experiment_id),
        json={
            "description": "Updated after protocol review",
            "change_reason": "other",
            "change_reason_note": "  Aligned with revised SOP  ",
        },
    )
    assert updated_other.status_code == 200, updated_other.text
    other_audit = _latest_audit_for_experiment(engine, experiment_id)
    assert other_audit.change_reason == "other"
    assert other_audit.change_reason_note == "Aligned with revised SOP"


def test_lifecycle_archive_restore_reopen_require_change_reason_and_persist_audit(planning):
    client, engine, actor = planning
    _planning_role(engine, actor, "admin")
    experiment_id = _create(client).json()["result"]["id"]
    run_id = _execution_rows(engine)[0]
    bound = _binding_command(
        client,
        experiment_id,
        {"bindings": [{"run_id": run_id, "unit": {"sample_role": "control"}}]},
    )
    assert bound.status_code == 200, bound.text

    transitions = f"/api/experiments/{experiment_id}/transitions"

    # Forward completion succeeds without change_reason.
    completed = client.post(
        transitions,
        headers=_headers(client, experiment_id),
        json={
            "action": "complete",
            "conclusion": "Done",
            "acknowledge_incomplete": True,
            "reason": "No responses configured",
        },
    )
    assert completed.status_code == 200, completed.text
    assert _latest_audit_for_experiment(engine, experiment_id).change_reason is None

    # Reopen requires change_reason (and note when other).
    for invalid in (
        {"action": "reopen", "reason": "Add follow-up runs"},
        {"action": "reopen", "reason": "Add follow-up runs", "change_reason": "other"},
    ):
        assert (
            client.post(
                transitions, headers=_headers(client, experiment_id), json=invalid
            ).status_code
            == 422
        )

    reopened = client.post(
        transitions,
        headers=_headers(client, experiment_id),
        json={
            "action": "reopen",
            "reason": "Add follow-up runs",
            "change_reason": "protocol_update",
        },
    )
    assert reopened.status_code == 200, reopened.text
    reopen_audit = _latest_audit_for_experiment(engine, experiment_id)
    assert reopen_audit.change_reason == "protocol_update"
    assert reopen_audit.change_reason_note is None

    # Archive requires change_reason (and note when other).
    for invalid in (
        {"action": "archive", "reason": "Campaign closed"},
        {"action": "archive", "reason": "Campaign closed", "change_reason": "other"},
    ):
        assert (
            client.post(
                transitions, headers=_headers(client, experiment_id), json=invalid
            ).status_code
            == 422
        )

    archived = client.post(
        transitions,
        headers=_headers(client, experiment_id),
        json={
            "action": "archive",
            "reason": "Campaign closed",
            "change_reason": "cleanup",
        },
    )
    assert archived.status_code == 200, archived.text
    archive_audit = _latest_audit_for_experiment(engine, experiment_id)
    assert archive_audit.change_reason == "cleanup"
    assert archive_audit.change_reason_note is None

    # Restore requires change_reason (and note when other).
    for invalid in (
        {"action": "restore", "reason": "Re-evaluate cohort"},
        {"action": "restore", "reason": "Re-evaluate cohort", "change_reason": "other"},
    ):
        assert (
            client.post(
                transitions, headers=_headers(client, experiment_id), json=invalid
            ).status_code
            == 422
        )

    restored = client.post(
        transitions,
        headers=_headers(client, experiment_id),
        json={
            "action": "restore",
            "reason": "Re-evaluate cohort",
            "change_reason": "other",
            "change_reason_note": "Audit requested re-analysis",
        },
    )
    assert restored.status_code == 200, restored.text
    restore_audit = _latest_audit_for_experiment(engine, experiment_id)
    assert restore_audit.change_reason == "other"
    assert restore_audit.change_reason_note == "Audit requested re-analysis"


def test_analysis_plan_revision_requires_change_reason_and_persists_audit(planning):
    client, engine, _ = planning
    experiment_id = _create(client).json()["result"]["id"]
    path = f"/api/experiments/{experiment_id}/analysis-plan"
    document = {"schema_version": 1, "primary_question": "best_condition"}

    for invalid in (
        {"document": document},
        {"document": document, "change_reason": "other"},
        {"document": document, "change_reason": "other", "change_reason_note": "  "},
    ):
        rejected = client.put(path, headers=_headers(client, experiment_id), json=invalid)
        assert rejected.status_code == 422, (invalid, rejected.text)

    revised = client.put(
        path,
        headers=_headers(client, experiment_id),
        json={"document": document, "change_reason": "protocol_update"},
    )
    assert revised.status_code == 200, revised.text
    audit = _latest_audit_for_experiment(engine, experiment_id)
    assert audit.change_reason == "protocol_update"
    assert audit.change_reason_note is None

    revised_other = client.put(
        path,
        headers=_headers(client, experiment_id),
        json={
            "document": {"schema_version": 1, "primary_question": "difference_from_control"},
            "change_reason": "other",
            "change_reason_note": "Switched primary question after design review",
        },
    )
    assert revised_other.status_code == 200, revised_other.text
    other_audit = _latest_audit_for_experiment(engine, experiment_id)
    assert other_audit.change_reason == "other"
    assert other_audit.change_reason_note == "Switched primary question after design review"


def test_responses_initial_create_allows_omission_while_edit_and_retire_require_change_reason(
    responses,
):
    client, engine, _, catalogue = responses
    experiment_id = _create(client).json()["result"]["id"]
    path = f"/api/experiments/{experiment_id}/responses"

    # Initial creation of brand-new responses succeeds without change_reason.
    created = client.put(
        path,
        headers=_headers(client, experiment_id),
        json={
            "responses": [
                {
                    "label": "Peak titer",
                    "position": 1,
                    "is_primary": True,
                    "objective": "maximize",
                    "spec": _spec(catalogue),
                }
            ]
        },
    )
    assert created.status_code == 200, created.text
    assert _latest_audit_for_experiment(engine, experiment_id).change_reason is None

    response_id = client.get(path).json()["responses"][0]["id"]

    # Editing or retiring an existing response requires change_reason (and note for other).
    for invalid in (
        {"responses": [{"id": response_id, "label": "Renamed titer"}]},
        {"responses": [{"id": response_id, "label": "Renamed titer"}], "change_reason": "other"},
        {"responses": [{"id": response_id, "retire": True}]},
        {"responses": [{"id": response_id, "retire": True}], "change_reason": "other"},
    ):
        rejected = client.put(path, headers=_headers(client, experiment_id), json=invalid)
        assert rejected.status_code == 422, (invalid, rejected.text)

    edited = client.put(
        path,
        headers=_headers(client, experiment_id),
        json={
            "responses": [{"id": response_id, "label": "Renamed titer"}],
            "change_reason": "recalibration",
        },
    )
    assert edited.status_code == 200, edited.text
    edit_audit = _latest_audit_for_experiment(engine, experiment_id)
    assert edit_audit.change_reason == "recalibration"
    assert edit_audit.change_reason_note is None

    retired = client.put(
        path,
        headers=_headers(client, experiment_id),
        json={
            "responses": [{"id": response_id, "retire": True}],
            "change_reason": "other",
            "change_reason_note": "Superseded by balance response",
        },
    )
    assert retired.status_code == 200, retired.text
    retire_audit = _latest_audit_for_experiment(engine, experiment_id)
    assert retire_audit.change_reason == "other"
    assert retire_audit.change_reason_note == "Superseded by balance response"
