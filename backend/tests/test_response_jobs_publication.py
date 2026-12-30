"""A real retained execution publishes its job pointer and history atomically.

A claim that lost its lease, whether to a later claim or to the reaper, publishes nothing.
Every audit row the job writes names the principal and receipt that queued it.
"""

from datetime import timedelta
from time import sleep
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import (
    AnalysisResult,
    AnalysisRun,
    AuditLog,
    ExperimentResponseResult,
    MeasurementType,
    ProcessPhase,
)
from app.services import retained_execution, stored_channel_eligibility
from app.services.scientific_methods import version_digest
from app.workers import job_queue, response_control
from app.workers.job_queue import transact
from tests.planning_fixtures import _create, _design_edit, _move_request
from tests.preview_fixtures import _consume_on_first_poll, _post, preview_job
from tests.response_fixtures import (
    _activate_plan,
    _experiment_with_runs,
    _put_responses,
    _recompute,
    _spec,
    _versions,
    claim_response,
    database_clock,
    publish_claimed_response,
    publish_next_response,
    publish_under_second_plan,
    release_claim,
    response_job,
    response_kind,
    run_claimed,
    skewed_application_clock,
)
from tests.response_fixtures import (
    responses as responses,
)
from tests.response_fixtures import (
    retained_study as retained_study,
)
from tests.retained_execution_fixtures import attach_retained_source, retained_run

pytestmark = pytest.mark.integration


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
        execution = db.get_one(AnalysisRun, subject.analysis_run_id)
        result = db.get_one(AnalysisResult, subject.analysis_result_id)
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
            pointer.plan_registration_id == study.registration_id and pointer.run_data_revision == 0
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


@pytest.mark.core
def test_one_response_version_reports_the_missing_phase_without_fallback(
    responses, guarded_database, tmp_path
):
    client, engine, _, catalogue = responses
    experiment_id, _, _ = _experiment_with_runs(client, engine, runs=0)
    with Session(engine) as db:
        metric = db.get_one(MeasurementType, catalogue["metric_id"])
        runs = []
        for name in ("With phase", "Without phase"):
            run = retained_run(
                db, metric, name=name, experiment_id=experiment_id, hours_offset=10.0
            )
            attach_retained_source(db, run, tmp_path, quota=not runs)
            runs.append(run.id)
        db.add(
            ProcessPhase(
                run_id=runs[0], phase_type="capture", start_time_hours=10, end_time_hours=11
            )
        )
        db.commit()

    run_ids = [str(run_id) for run_id in runs]
    _activate_plan(engine, catalogue, source_unit_ids=[catalogue["unit_id"]])
    restricted = _spec(catalogue, "sample_mean:v1")
    restricted["selection"] = {
        "window": {
            "kind": "phase",
            "phase": {"policy": "unique_phase_type:v1", "phase_type": "capture"},
        }
    }
    created = _put_responses(
        client,
        experiment_id,
        {
            "responses": [
                {"label": "Phase mean", "position": 1, "is_primary": True, "spec": restricted},
                {"label": "Last", "position": 2, "spec": _spec(catalogue, "last:v1")},
            ]
        },
    )
    assert created.status_code == 200, created.text
    definitions = _versions(client, experiment_id)

    def publish(label, selected_runs):
        version_id = definitions[label]["active_spec"]["id"]
        admitted = _recompute(
            client, experiment_id, {"run_ids": selected_runs, "spec_version_ids": [version_id]}
        )
        assert admitted.status_code == 202, admitted.text
        for _ in selected_runs:
            publish_claimed_response(
                engine,
                claim_response(engine),
                database_url=guarded_database.database_url,
                storage_root=tmp_path,
            )
        return version_id

    publish("Last", [run_ids[1]])
    restricted_version_id = publish("Phase mean", run_ids)

    matrix = client.get(f"/api/experiments/{experiment_id}/matrix")
    assert matrix.status_code == 200, matrix.text
    cells = {
        (row["id"], cell["response_id"]): cell
        for row in matrix.json()["rows"]
        for cell in row["cells"]
    }
    assert cells[run_ids[1], definitions["Last"]["id"]]["scalar"]["value"] == 3

    history = client.get("/api/analysis-runs", params={"run_id": run_ids[0]})
    assert history.status_code == 200, history.text
    assert history.json()["total"] == 1
    assert not history.json()["has_more"]
    [analysis] = history.json()["analysis_runs"]
    assert analysis["run_id"] == run_ids[0]
    detail = client.get(f"/api/analysis-runs/{analysis['id']}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["id"] == analysis["id"]
    [result] = detail.json()["results"]
    assert result["scalar_outputs"]["value"] == 2
    assert result["scalar_outputs"]["unit"] == "g/L-synthetic"

    absent = client.get("/api/analysis-runs", params={"run_id": str(uuid4())})
    assert absent.status_code == 200, absent.text
    assert absent.json()["analysis_runs"] == []
    assert absent.json()["total"] == 0
    assert not absent.json()["has_more"]

    with_phase, without_phase = (
        cells[run_id, definitions["Phase mean"]["id"]] for run_id in run_ids
    )
    assert (
        with_phase["spec_version_id"] == without_phase["spec_version_id"] == restricted_version_id
    )
    assert with_phase["scalar"]["value"] == 2
    assert (
        without_phase["scalar"]["outcome"],
        without_phase["scalar"]["reason"],
        without_phase["scalar"]["value"],
    ) == (
        "missing",
        "phase_missing",
        None,
    )


def test_analysis_history_labels_and_groups_retained_response_executions(retained_study):
    study = retained_study
    publish_next_response(study)
    params = {"run_id": str(study.run_id), "limit": 1}
    initial = study.client.get("/api/analysis-runs", params=params)
    assert initial.status_code == 200, initial.text
    [first] = initial.json()["analysis_runs"]
    assert first["study_response"] == {
        "experiment_id": str(study.experiment_id),
        "experiment_name": "Retained study",
        "response_id": study.response_id,
        "response_label": "Mean",
    }
    [result] = first["results"]
    assert result["variable_display_name"] == "Synthetic titer"
    assert result["scalar_outputs"]["value"] == 2
    assert result["scalar_outputs"]["unit"] == "g/L-synthetic"

    publish_under_second_plan(study)
    grouped = study.client.get("/api/analysis-runs", params={**params, "group_responses": True})
    assert grouped.status_code == 200, grouped.text
    assert grouped.json()["total"] == 1
    [latest] = grouped.json()["analysis_runs"]
    assert latest["id"] != first["id"]
    assert latest["older_execution_count"] == 1

    older = study.client.get("/api/analysis-runs", params={**params, "older_than": latest["id"]})
    assert older.status_code == 200, older.text
    assert older.json()["total"] == 1
    assert [row["id"] for row in older.json()["analysis_runs"]] == [first["id"]]


@pytest.fixture
def legacy_airflow_resolver(monkeypatch):
    with monkeypatch.context() as before_gas_checks:
        before_gas_checks.setattr(
            retained_execution, "RESOLVER_IMPLEMENTATION_DIGEST", version_digest("resolver", 8)
        )
        before_gas_checks.setattr(
            stored_channel_eligibility, "gas_flow_stamp_matches", lambda *_: True
        )
        yield before_gas_checks


@pytest.mark.parametrize("retained_study", [("airflow_lpm", "mol/h")], indirect=True)
def test_a_published_mean_of_unchecked_airflow_becomes_stale(
    legacy_airflow_resolver, retained_study
):
    study = retained_study
    publish_next_response(study)
    assert _published(study).cell["freshness"] == "current"

    legacy_airflow_resolver.undo()
    published = _published(study)
    assert published.cell["freshness"] == "stale"
    assert published.cell["freshness_reasons"] == ["resolver_changed"]
    [entry] = published.history["entries"]
    assert entry["publication"] == {"freshness_reasons": ["resolver_changed"]}
    assert entry["science"]["scalar"]["value"] == 2.0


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
    original = response_control.publish_retained_execution

    def cross_deadline(db, publication, guard, **kwargs):
        published = original(db, publication, guard, **kwargs)
        fenced.append(True)
        remaining = (claim.wall_deadline_at - database_clock(study.engine)).total_seconds()
        sleep(max(0, remaining) + 0.1)
        return published

    monkeypatch.setattr(response_control, "publish_retained_execution", cross_deadline)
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
        "jobs",
        study.job_id,
        timedelta(seconds=121),
        "claimed_at",
        "lease_expires_at",
        "sql_deadline_at",
        "wall_deadline_at",
    )
    assert transact(study.engine, job_queue.reap) == 1
    return claim_response(study.engine, owner="successor") if superseded else None


@pytest.mark.parametrize(
    ("superseded", "moment"),
    [(False, "before_its_body"), (True, "before_it_publishes")],
    ids=["killed-before-its-body", "superseded-before-it-publishes"],
)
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
    assert [
        (entry["analysis_run_id"], entry["publication"]) for entry in published.history["entries"]
    ] == [(execution_id, {"freshness_reasons": []})]
    assert published.cell["analysis_run_id"] == execution_id


def test_a_job_whose_plan_is_switched_away_and_back_publishes_the_current_cell(
    retained_study, monkeypatch
):
    study = retained_study
    first = claim_response(study.engine)
    original = response_control.prepare_retained_scalar
    switched = []

    def switch_plan_away_and_back(*args, **kwargs):
        prepared = original(*args, **kwargs)
        if not switched:
            switched.append(True)
            second = publish_under_second_plan(study)
            assert _published(study).cell["plan_registration_id"] == str(second)
            assert _activate_plan(study.engine, study.catalogue, **study.plan) == (
                study.registration_id
            )
        return prepared

    monkeypatch.setattr(response_control, "prepare_retained_scalar", switch_plan_away_and_back)
    publish_claimed_response(
        study.engine, first, database_url=study.database_url, storage_root=study.root
    )
    job = study.client.get(f"/api/response-jobs/{first.job_id}").json()
    assert job["state"] == "succeeded"
    cell = _published(study).cell
    assert (cell["freshness"], cell["freshness_reasons"]) == ("current", [])
    assert cell["analysis_run_id"] == job["result"]["analysis_run_id"]
    assert cell["plan_registration_id"] == str(study.registration_id)
    with Session(study.engine) as db:
        pointer = db.query(ExperimentResponseResult).one()
        assert pointer.job_id == first.job_id


@pytest.mark.parametrize("outcome", ["cancelled_with_preview", "run_moved"])
def test_unpublished_attempts_leave_analysis_plan_revision_unmarked(
    retained_study, monkeypatch, outcome
):
    study = retained_study
    client, experiment_id = study.client, study.experiment_id
    job_path = f"/api/response-jobs/{study.job_id}"
    if outcome == "cancelled_with_preview":
        job = client.get(job_path)
        cancelled = client.post(
            f"{job_path}/cancel",
            headers={"Idempotency-Key": str(uuid4()), "If-Match": job.headers["ETag"]},
        )
        assert cancelled.status_code == 200, cancelled.text
        assert client.get(job_path).json()["state"] == "cancelled"

        _consume_on_first_poll(monkeypatch, study, study.root)
        preview = _post(study, spec=_spec(study.catalogue, "sample_mean:v1"))
        assert preview.status_code == 200, preview.text
        assert preview_job(study.engine).state == "succeeded"
    else:
        created = _create(client)
        assert created.status_code == 201, created.text
        moved, _ = _move_request(
            client,
            [
                {
                    "run_id": str(study.run_id),
                    "expected_home_experiment_id": str(experiment_id),
                    "experiment_id": created.json()["result"]["id"],
                    "unit": {"sample_role": "treatment"},
                }
            ],
        )
        assert moved.status_code == 200, moved.text
        publish_next_response(study)
        job = client.get(job_path).json()
        assert job["state"] == "succeeded"
        assert job["result"]["analysis_run_id"]

    edited = _design_edit(
        client,
        experiment_id,
        "analysis-plan",
        {
            "document": {"schema_version": 1, "primary_question": "best_condition"},
            "change_reason": "protocol_update",
        },
    )
    assert edited.status_code == 200, edited.text
    response = client.get(f"/api/experiments/{experiment_id}/analysis-plan")
    assert response.status_code == 200, response.text
    row = response.json()["current"]
    assert row["after_results"] is False
    assert row["results_evidence"] == {}
