"""A real retained execution publishes its job pointer and history atomically.

A claim that lost its lease, whether to a later claim or to the reaper, publishes nothing.
Every audit row the job writes names the principal and receipt that queued it.
"""

from datetime import timedelta
from time import sleep
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import (
    AnalysisResult,
    AnalysisRun,
    AuditLog,
    ExperimentResponseResult,
    MeasurementType,
)
from app.workers import job_queue, response_control
from app.workers.job_queue import transact
from tests.response_fixtures import (
    _activate_plan,
    _put_responses,
    _recompute,
    _spec,
    _versions,
    claim_response,
    database_clock,
    release_claim,
    response_job,
    response_kind,
    run_claimed,
    skewed_application_clock,
)
from tests.response_fixtures import (
    responses as responses,
)
from tests.retained_execution_fixtures import attach_retained_source, retained_run

pytestmark = pytest.mark.integration


@pytest.fixture
def retained_study(responses, guarded_database, tmp_path):
    """Admit one response job over a run with a retained source, so it can really publish."""
    client, engine, actor, catalogue = responses
    created = client.post(
        "/api/experiments",
        headers={"Idempotency-Key": str(uuid4())},
        json={"name": "Retained study", "experiment_type": "optimization"},
    )
    experiment_id = UUID(created.json()["result"]["id"])
    with Session(engine) as db:
        metric = db.get(MeasurementType, catalogue["metric_id"])
        run = retained_run(
            db,
            metric,
            name="Retained run",
            experiment_id=experiment_id,
            unit_id=catalogue["unit_id"],
        )
        attach_retained_source(db, run, tmp_path)
        db.commit()
        run_id = run.id
    registration_id = _activate_plan(engine, catalogue, source_unit_ids=[catalogue["unit_id"]])
    written = _put_responses(
        client,
        experiment_id,
        {"responses": [{
            "label": "Mean", "position": 1, "is_primary": True,
            "spec": _spec(catalogue, "sample_mean:v1"),
        }]},
    )
    assert written.status_code == 200, written.text
    definition = _versions(client, experiment_id)["Mean"]
    admitted = _recompute(
        client,
        experiment_id,
        {"run_ids": [str(run_id)], "spec_version_ids": [definition["active_spec"]["id"]]},
    )
    assert admitted.status_code == 202, admitted.text
    return SimpleNamespace(
        client=client, engine=engine, root=tmp_path, database_url=guarded_database.database_url,
        experiment_id=experiment_id, run_id=run_id, response_id=definition["id"],
        spec_version_id=definition["active_spec"]["id"], catalogue=catalogue,
        registration_id=registration_id, job_id=response_job(engine)[1].id,
        principal_id=actor.id, receipt_id=UUID(admitted.headers["Command-Receipt-ID"]),
    )


def _run(study, claim):
    return run_claimed(claim, database_url=study.database_url, storage_root=study.root)


def _published(study):
    """Read what the API shows as published for the study's one job and cell."""
    client = study.client
    job = client.get(f"/api/response-jobs/{study.job_id}")
    assert job.status_code == 200, job.text
    executions = client.get("/api/analysis-runs", params={"limit": 10})
    assert executions.status_code == 200, executions.text
    history = client.get(
        f"/api/experiments/{study.experiment_id}/responses/{study.response_id}/history",
        params={"run_id": str(study.run_id)},
    )
    assert history.status_code == 200, history.text
    matrix = client.get(f"/api/experiments/{study.experiment_id}/matrix")
    assert matrix.status_code == 200, matrix.text
    return SimpleNamespace(
        job=job.json(),
        executions=[row["id"] for row in executions.json()["analysis_runs"]],
        history=history.json(),
        cell=matrix.json()["rows"][0]["cells"][0],
    )


def test_real_retained_execution_publishes_job_pointer_and_history_atomically(
    retained_study, monkeypatch
):
    study = retained_study
    claim = claim_response(study.engine)
    before = database_clock(study.engine)
    with monkeypatch.context() as patch:
        skewed_application_clock(patch)
        assert _run(study, claim) is None
    after = database_clock(study.engine)
    subject, job = response_job(study.engine)
    assert job.state == "succeeded" and job.lease_token is None
    with Session(study.engine) as db:
        execution = db.get(AnalysisRun, subject.analysis_run_id)
        result = db.get(AnalysisResult, subject.analysis_result_id)
        assert (
            execution.analysis_type == "scientific_scalar"
            and execution.input_manifest_id is not None
        )
        assert result.scalar_outputs["value"] == 2
        pointer = db.query(ExperimentResponseResult).filter_by(job_id=job.id).one()
        assert (pointer.spec_version, pointer.analysis_run_id, pointer.input_manifest_id) == (
            1,
            execution.id,
            execution.input_manifest_id,
        )
        assert (
            pointer.plan_registration_id == study.registration_id
            and pointer.run_data_revision == 0
        )
        assert before <= pointer.published_at <= job.finished_at <= after
        audits = (
            db.query(AuditLog)
            .filter(AuditLog.target_id.in_([str(job.id), str(study.run_id)]))
            .count()
        )
        assert audits >= 2
    published = _published(study)
    assert published.job["state"] == "succeeded"
    assert published.job["result"]["analysis_run_id"] == str(execution.id)
    assert published.executions == [str(execution.id)]
    assert published.cell["analysis_run_id"] == str(execution.id)
    detail = study.client.get(f"/api/analysis-runs/{execution.id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["results"][0]["warnings"] == []
    assert _run(study, claim).code == "lease_lost"
    assert _published(study) == published


def test_every_audit_row_of_a_job_names_the_principal_and_receipt_that_queued_it(
    retained_study,
):
    study = retained_study
    assert release_claim(study.engine, claim_response(study.engine), "busy_contention") == (
        "queued"
    )

    assert _run(study, claim_response(study.engine)) is None

    with Session(study.engine) as db:
        rows = db.execute(
            select(AuditLog.target_type, AuditLog.principal_id, AuditLog.receipt_id)
            .where(AuditLog.request_id == f"worker:{study.job_id}")
            .order_by(AuditLog.id)
        ).all()
    queued_by = (study.principal_id, study.receipt_id)
    assert rows == [("response_job", *queued_by), ("run", *queued_by), ("response_job", *queued_by)]


def test_a_deadline_that_passes_after_the_fence_publishes_nothing(retained_study, monkeypatch):
    study = retained_study
    claim = claim_response(
        study.engine, response_kind(wall_deadline_seconds=4, sql_deadline_seconds=3)
    )
    fenced = []
    original = response_control.publish_retained_scalar

    def cross_deadline(db, publication, guard, **kwargs):
        published = original(db, publication, guard, **kwargs)
        fenced.append(True)
        remaining = (claim.wall_deadline_at - database_clock(study.engine)).total_seconds()
        sleep(max(0, remaining) + 0.1)
        return published

    monkeypatch.setattr(response_control, "publish_retained_scalar", cross_deadline)
    with monkeypatch.context() as patch:
        skewed_application_clock(patch, skew=-timedelta(hours=1))
        refused = _run(study, claim)
    assert fenced and refused.code == "deadline_exceeded"
    assert release_claim(study.engine, claim, refused.code) == "failed"
    published = _published(study)
    assert published.job["state"] == "failed"
    assert published.job["failure_code"] == "deadline_exceeded"
    assert published.job["result"] is None
    assert published.executions == [] and published.history["total"] == 0
    assert published.cell["analysis_run_id"] is None
    with Session(study.engine) as db:
        assert db.query(AnalysisRun).filter_by(analysis_type="scientific_scalar").count() == 0
        assert db.query(ExperimentResponseResult).count() == 0


def _lose_lease(study, backdate_row, *, superseded):
    """Let the claim's lease lapse and the reaper requeue the job; a successor may claim it."""
    backdate_row(
        "jobs", study.job_id, timedelta(seconds=121),
        "claimed_at", "lease_expires_at", "sql_deadline_at", "wall_deadline_at",
    )
    assert transact(study.engine, job_queue.reap) == 1
    return claim_response(study.engine, owner="successor") if superseded else None


@pytest.mark.core
@pytest.mark.parametrize("superseded", [True, False], ids=["superseded", "killed"])
@pytest.mark.parametrize("moment", ["before_its_body", "before_it_publishes"])
def test_a_claim_that_lost_its_lease_publishes_nothing(
    retained_study, backdate_row, monkeypatch, superseded, moment
):
    study = retained_study
    stale = claim_response(study.engine)
    successors = []
    with monkeypatch.context() as patch:
        if moment == "before_its_body":
            successors.append(_lose_lease(study, backdate_row, superseded=superseded))
        else:
            original = response_control.begin_retained_publication

            def lose_lease_first(*args, **kwargs):
                successors.append(_lose_lease(study, backdate_row, superseded=superseded))
                return original(*args, **kwargs)

            patch.setattr(response_control, "begin_retained_publication", lose_lease_first)
        refused = _run(study, stale)
    assert refused.code == "lease_lost"
    assert release_claim(study.engine, stale, refused.code) is None
    nothing = _published(study)
    assert nothing.job["state"] == ("running" if superseded else "queued")
    assert nothing.job["attempt_count"] == (2 if superseded else 1)
    assert nothing.job["failure_code"] is None and nothing.job["result"] is None
    assert nothing.executions == [] and nothing.history["total"] == 0
    assert nothing.cell["analysis_run_id"] is None
    with Session(study.engine) as db:
        assert db.query(AnalysisRun).filter_by(analysis_type="scientific_scalar").count() == 0
        assert db.query(ExperimentResponseResult).count() == 0
    if not superseded:
        return
    [successor] = successors
    assert successor.job_id == study.job_id and successor.token != stale.token
    assert _run(study, successor) is None
    published = _published(study)
    execution_id = published.job["result"]["analysis_run_id"]
    assert published.job["state"] == "succeeded" and published.job["attempt_count"] == 2
    assert published.executions == [execution_id]
    assert [(entry["analysis_run_id"], entry["publication"])
            for entry in published.history["entries"]] == [(execution_id, {"freshness_reasons": []})]
    assert published.cell["analysis_run_id"] == execution_id


def test_a_job_whose_plan_is_switched_away_and_back_publishes_the_current_cell(
    retained_study, monkeypatch
):
    study = retained_study
    plan_a = {"source_unit_ids": [study.catalogue["unit_id"]]}
    selection = {"run_ids": [str(study.run_id)], "spec_version_ids": [study.spec_version_id]}
    first = claim_response(study.engine)
    original = response_control.prepare_retained_scalar
    later = []

    def switch_plan_away_and_back(*args, **kwargs):
        prepared = original(*args, **kwargs)
        if not later:
            plan_b = _activate_plan(
                study.engine, study.catalogue, **plan_a, rationale="A second reviewed plan"
            )
            admitted = _recompute(study.client, study.experiment_id, selection)
            assert admitted.status_code == 202, admitted.text
            later.append(claim_response(study.engine, owner="later"))
            assert _run(study, later[0]) is None
            assert _published(study).cell["plan_registration_id"] == str(plan_b)
            assert _activate_plan(study.engine, study.catalogue, **plan_a) == study.registration_id
        return prepared

    monkeypatch.setattr(response_control, "prepare_retained_scalar", switch_plan_away_and_back)
    assert _run(study, first) is None
    job = study.client.get(f"/api/response-jobs/{first.job_id}").json()
    assert job["state"] == "succeeded"
    cell = _published(study).cell
    assert (cell["freshness"], cell["freshness_reasons"]) == ("current", [])
    assert cell["analysis_run_id"] == job["result"]["analysis_run_id"]
    assert cell["plan_registration_id"] == str(study.registration_id)
    with Session(study.engine) as db:
        pointer = db.query(ExperimentResponseResult).one()
        assert pointer.job_id == first.job_id
