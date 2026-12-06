"""Exercise system response selection and retry against retained results."""

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.kernel.system_identity import SYSTEM_PRINCIPAL_ID
from app.models.domain import AuditLog, Job, ResponseJobBatch, ServicePrincipal
from app.schemas.experiment_responses import SystemRefreshRequest
from app.services.system_commands import execute_system_command
from tests.planning_fixtures import _transition
from tests.response_fixtures import (
    _activate_plan,
    _put_responses,
    _spec,
    _versions,
    claim_response,
    publish_next_response,
    release_claim,
    run_claimed,
)
from tests.response_fixtures import responses as responses
from tests.response_fixtures import retained_study as retained_study

pytestmark = pytest.mark.integration
_CAUSE = "reviewed plan registration 2"


def _refresh(study, *, cause=_CAUSE, selection=None):
    with Session(study.engine) as db:
        return execute_system_command(
            db,
            workspace_id=DEVELOPMENT_SANDBOX_ID,
            experiment_id=study.experiment_id,
            refresh=SystemRefreshRequest(
                **(study.selection if selection is None else selection), cause=cause
            ),
        )


def _job_count(study, admission):
    with Session(study.engine) as db:
        return db.get_one(ResponseJobBatch, admission.receipt.result_id).job_count


@pytest.fixture
def stale_study(retained_study):
    publish_next_response(retained_study)
    _activate_plan(
        retained_study.engine,
        retained_study.catalogue,
        **retained_study.plan,
        rationale="New approval",
    )
    return retained_study


def test_reactivation_can_retry_the_revoked_job_with_the_same_cause(stale_study):
    study = stale_study
    admitted = _refresh(study)
    with Session(study.engine) as db:
        db.get_one(ServicePrincipal, SYSTEM_PRINCIPAL_ID).is_active = False
        db.commit()
    for cause in ("reviewed plan registration 2", "new triggering change"):
        with pytest.raises(HTTPException) as refused:
            _refresh(study, cause=cause)
        assert (refused.value.status_code, refused.value.detail) == (
            401,
            {"code": "credential_revoked"},
        )
    claim = claim_response(study.engine)
    assert claim is not None
    refused_job = run_claimed(claim, database_url=study.database_url, storage_root=study.root)
    assert refused_job is not None and refused_job.code == "authority_revoked"
    assert release_claim(study.engine, claim, refused_job.code) == "failed"
    with Session(study.engine) as db:
        job = db.get_one(Job, claim.job_id)
        assert (job.principal_id, job.receipt_id, job.error_code) == (
            SYSTEM_PRINCIPAL_ID,
            admitted.receipt.id,
            "authority_revoked",
        )
        refusals = db.scalars(
            select(AuditLog).filter_by(
                principal_id=SYSTEM_PRINCIPAL_ID,
                action="refuse",
                target_type="system_command",
            )
        ).all()
        assert {row.after_json["cause"] for row in refusals} == {
            "reviewed plan registration 2",
            "new triggering change",
        }

    with Session(study.engine) as db:
        db.get_one(ServicePrincipal, SYSTEM_PRINCIPAL_ID).is_active = True
        db.commit()
    retried = _refresh(study)
    assert retried.receipt.id != admitted.receipt.id
    assert retried.receipt.idempotency_key != admitted.receipt.idempotency_key
    assert _job_count(study, retried) == 1
    assert _refresh(study).receipt.id == retried.receipt.id
    assert publish_next_response(study).job_id != claim.job_id
    assert _refresh(study).receipt.id == retried.receipt.id


@pytest.mark.parametrize(
    "reason", ["retained_storage_busy", "retained_reservation_inactive", "retained_file_changed"]
)
def test_system_retries_transient_storage_refusals_within_its_cap(stale_study, reason):
    study = stale_study
    for _ in range(3):
        assert _job_count(study, _refresh(study)) == 1
        claim = claim_response(study.engine)
        assert claim is not None
        assert (
            release_claim(study.engine, claim, "storage_refused", detail={"refusal": reason})
            == "failed"
        )
    assert _job_count(study, _refresh(study, cause="Another request for the same inputs")) == 0
    assert claim_response(study.engine) is None
    with Session(study.engine) as db:
        assert (
            db.scalar(
                select(func.count())
                .select_from(Job)
                .filter_by(principal_id=SYSTEM_PRINCIPAL_ID, state="failed")
            )
            == 3
        )


@pytest.mark.parametrize(
    ("error", "detail"),
    [
        ("storage_refused", {"refusal": "retained_record_limit"}),
        ("storage_refused", {"refusal": "retained_reservation_exhausted"}),
        ("storage_refused", None),
        ("spec_version_stale", None),
        ("deadline_exceeded", None),
        ("sql_deadline_exceeded", None),
        ("internal_error", None),
    ],
)
def test_system_leaves_potentially_input_bound_failures_for_a_person(stale_study, error, detail):
    study = stale_study
    assert _job_count(study, _refresh(study)) == 1
    claim = claim_response(study.engine)
    assert claim is not None
    assert release_claim(study.engine, claim, error, detail=detail) == "failed"
    assert _job_count(study, _refresh(study, cause="Another request for the same inputs")) == 0
    assert claim_response(study.engine) is None


def test_interrupted_workers_do_not_spend_the_system_attempt_budget(stale_study):
    study = stale_study
    for error in (
        "busy_contention",
        "worker_stopped",
        "lease_expired",
        "lease_lost",
        "busy_contention",
        "worker_stopped",
        "busy_contention",
    ):
        assert _job_count(study, _refresh(study)) == 1
        claim = claim_response(study.engine)
        assert claim is not None
        assert release_claim(study.engine, claim, error) == "failed"
    assert _job_count(study, _refresh(study)) == 0
    assert claim_response(study.engine) is None


def test_system_refresh_skips_results_stale_from_a_definition_edit(retained_study):
    study = retained_study
    publish_next_response(study)
    edited = _put_responses(
        study.client,
        study.experiment_id,
        {
            "responses": [
                {"id": study.response_id, "spec": _spec(study.catalogue, "max:v1")},
            ]
        },
    )
    assert edited.status_code == 200, edited.text
    new_version = _versions(study.client, study.experiment_id)["Mean"]["active_spec"]["id"]
    _activate_plan(study.engine, study.catalogue, **study.plan, rationale="New approval")
    selection = {**study.selection, "spec_version_ids": [new_version]}
    assert _job_count(study, _refresh(study, selection=selection)) == 0
    assert claim_response(study.engine) is None


def test_system_refresh_refuses_and_audits_a_completed_experiment(retained_study):
    study = retained_study
    publish_next_response(study)
    started = _transition(study.client, study.experiment_id, {"action": "start"})
    assert started.status_code == 200, started.text
    completed = _transition(
        study.client,
        study.experiment_id,
        {
            "action": "complete",
            "conclusion": "Reviewed the results.",
            "acknowledge_incomplete": True,
            "reason": "Completed after reviewing the retained response.",
        },
    )
    assert completed.status_code == 200, completed.text
    _activate_plan(study.engine, study.catalogue, **study.plan, rationale="New approval")
    with pytest.raises(HTTPException) as refused:
        _refresh(study)
    assert (refused.value.status_code, refused.value.detail) == (
        409,
        {"code": "experiment_not_editable"},
    )
    with Session(study.engine) as db:
        audit = db.scalars(
            select(AuditLog).filter_by(
                principal_id=SYSTEM_PRINCIPAL_ID,
                action="refuse",
                target_type="system_command",
            )
        ).one()
        assert audit.workspace_id == DEVELOPMENT_SANDBOX_ID
        assert audit.receipt_id is None
        assert audit.after_json["code"] == "experiment_not_editable"
        assert audit.after_json["cause"] == _CAUSE
