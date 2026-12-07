"""Exercise automatic recompute through worker checks, the command path and PostgreSQL."""

from dataclasses import replace
from threading import Event
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.db import workspace_readiness
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    AnalysisResult,
    AuditLog,
    CommandReceipt,
    Job,
    MeasurementType,
    ResponseJob,
    Role,
    ScientificStorageBudget,
    Workspace,
    WorkspaceMembership,
)
from app.services import response_jobs, retained_execution, scientific_admission, scientific_methods
from app.services.system_recompute import WAKE_KIND, check_recompute
from app.workers import response_control, system_recompute
from app.workers.job_wake import JobWake
from tests.factories.platform_admins import commit_platform_admin
from tests.migration_fixtures import _alembic
from tests.planning_fixtures import complete_retained_study
from tests.response_fixtures import (
    _activate_plan,
    _put_responses,
    _recompute,
    _spec,
    _titer_selection,
    _versions,
    claim_response,
    publish_claimed_response,
    publish_next_response,
    release_claim,
    started_thread,
    wait_until,
)
from tests.response_fixtures import responses as responses
from tests.response_fixtures import retained_study as retained_study
from tests.retained_execution_fixtures import attach_retained_source, retained_run

pytestmark = pytest.mark.integration


def _check(study):
    with study.engine.connect() as connection:
        check_recompute(connection, stopping=lambda: False)


def _status(client):
    response = client.get("/api/catalogue-status")
    assert response.status_code == 200, response.text
    return response.json()["recompute"]


def _cell(study):
    response = study.client.get(f"/api/experiments/{study.experiment_id}/matrix")
    assert response.status_code == 200, response.text
    [row] = response.json()["rows"]
    [cell] = row["cells"]
    return cell


def _add_runs(study, experiment_id, workspace_id, count):
    with Session(study.engine) as db, db.begin():
        metric = db.get_one(MeasurementType, study.catalogue["metric_id"])
        run_ids = []
        for index in range(count):
            run = retained_run(
                db,
                metric,
                name=f"Retained run {index}",
                experiment_id=experiment_id,
                unit_id=study.catalogue["unit_id"],
                workspace_id=workspace_id,
            )
            attach_retained_source(db, run, study.root, quota=False)
            run_ids.append(str(run.id))
    return run_ids


def _another_study(study, workspace_id):
    created = study.client.post(
        "/api/experiments",
        headers={"Idempotency-Key": str(uuid4())},
        json={"name": "Another retained study", "experiment_type": "optimization"},
    )
    assert created.status_code == 201, created.text
    experiment_id = UUID(created.json()["result"]["id"])
    runs = _add_runs(study, experiment_id, workspace_id, 1)
    written = _put_responses(
        study.client,
        experiment_id,
        {
            "responses": [
                {
                    "label": "Titer",
                    "position": 1,
                    "is_primary": True,
                    "spec": _spec(study.catalogue),
                }
            ]
        },
    )
    assert written.status_code == 200, written.text
    version = _versions(study.client, experiment_id)["Titer"]["active_spec"]["id"]
    admitted = _recompute(
        study.client, experiment_id, {"run_ids": runs, "spec_version_ids": [version]}
    )
    assert admitted.status_code == 202, admitted.text
    publish_next_response(study)
    return experiment_id


def _new_workspace(study, actor):
    workspace_id = uuid4()
    with Session(study.engine) as db, db.begin():
        db.add(Workspace(id=workspace_id, slug="second-study", name="Second study workspace"))
        db.flush()
        db.add_all(
            [
                WorkspaceMembership(
                    workspace_id=workspace_id,
                    user_id=actor.id,
                    role_id=db.scalar(select(Role.id).where(Role.name == "scientist")),
                ),
                ScientificStorageBudget(
                    workspace_id=workspace_id,
                    retained_limit_bytes=64 * 1024**2,
                    accounted_bytes=0,
                    reserved_bytes=0,
                    measurement_digest="a" * 64,
                ),
            ]
        )
    return workspace_id


@pytest.fixture
def release(monkeypatch):
    evaluate = retained_execution.evaluate

    def change(value=3.5, *, version=None):
        if version is None:
            version = scientific_methods.EVALUATOR_VERSION + 1
        digest = scientific_methods.version_digest("evaluator", version)
        monkeypatch.setattr(scientific_methods, "EVALUATOR_VERSION", version)
        for module in (scientific_methods, response_jobs, response_control):
            monkeypatch.setattr(module, "IMPLEMENTATION_DIGEST", digest)

        def changed_result(*args, **kwargs):
            return replace(
                evaluate(*args, **kwargs),
                value=value,
                evaluator_version=version,
                implementation_digest=digest,
            )

        monkeypatch.setattr(retained_execution, "evaluate", changed_result)

    return change


@pytest.fixture
def historical_study(release, request):
    """Admit the original response with the previous evaluator."""
    release(2.0, version=1)
    return request.getfixturevalue("retained_study")


def test_one_check_admits_editable_and_completed_experiments_across_workspaces(
    retained_study, responses, monkeypatch, release
):
    study = retained_study
    _, _, actor, _ = responses
    publish_next_response(study)
    complete_retained_study(study)
    editable_id = _another_study(study, DEVELOPMENT_SANDBOX_ID)
    other_workspace_id = _new_workspace(study, actor)
    with monkeypatch.context() as foreign:
        foreign.setitem(study.client.headers, "X-Workspace-ID", str(other_workspace_id))
        other_id = _another_study(study, other_workspace_id)

    release()
    _check(study)

    with Session(study.engine) as db:
        admissions = set(
            db.execute(
                select(ResponseJob.workspace_id, ResponseJob.experiment_id)
                .join(Job, Job.id == ResponseJob.id)
                .where(Job.credential_kind == "system", Job.state == "queued")
            ).tuples()
        )
    assert admissions == {
        (DEVELOPMENT_SANDBOX_ID, study.experiment_id),
        (DEVELOPMENT_SANDBOX_ID, editable_id),
        (other_workspace_id, other_id),
    }
    study.client.headers["X-Workspace-ID"] = str(DEVELOPMENT_SANDBOX_ID)
    assert _status(study.client)["pending_cells"] == 2
    study.client.headers["X-Workspace-ID"] = str(other_workspace_id)
    assert _status(study.client)["pending_cells"] == 1


def test_unrelated_catalogue_platform_write_wakes_and_settles_without_admitting_jobs(
    retained_study, responses, api_client
):
    study = retained_study
    publish_next_response(study)
    _check(study)
    previous = _status(study.client)
    assert previous["status"] == "settled"

    listener = JobWake(study.database_url, [WAKE_KIND], retry_seconds=0.05, idle_seconds=0.05)
    stopping = Event()
    wake = listener.event(WAKE_KIND)
    listening = started_thread(listener.run_until_stopped, stopping)
    assert wake.wait(10)
    wake.clear()
    waiting, poll = Event(), wake.wait

    def wait_for_wake(timeout=None):
        waiting.set()
        return poll(timeout)

    wake.wait = wait_for_wake
    running = started_thread(
        system_recompute.run_until_stopped, study.engine, stopping, wake=wake, interval_seconds=3600
    )
    try:
        assert waiting.wait(10)
        admin = commit_platform_admin("catalogue-recompute-admin")
        api_client(principal=admin, client=study.client)
        written = study.client.post("/api/metrics", json={"display_name": "Recompute notification"})
        assert written.status_code == 201, written.text
        api_client(principal=responses[2], client=study.client)
        wait_until(lambda: _status(study.client)["generation"] != previous["generation"])
        settled = _status(study.client)
        assert settled == {**previous, "generation": settled["generation"]}
        assert _cell(study)["freshness"] == "current"
        with Session(study.engine) as db:
            assert db.scalar(select(func.count(Job.id)).where(Job.credential_kind == "system")) == 0
    finally:
        stopping.set()
        wake.set()
        running.join(10)
        listening.join(10)
        assert not running.is_alive() and not listening.is_alive()


def test_relevant_catalogue_change_waits_for_plan_activation_then_recomputes(retained_study):
    study = retained_study
    publish_next_response(study)
    with Session(study.engine) as db, db.begin():
        db.get_one(
            MeasurementType, study.catalogue["metric_id"]
        ).description = "Revised description"
    _check(study)
    blocked = _status(study.client)
    assert (blocked["status"], blocked["blocked_reason"], blocked["pending_cells"]) == (
        "blocked",
        "pilot_plan_stale",
        1,
    )
    assert _cell(study)["freshness_reasons"] == ["catalogue_changed"]
    _activate_plan(study.engine, study.catalogue, **study.plan)
    _check(study)
    assert _cell(study)["refresh"]["status"] == "queued"
    publish_next_response(study)
    _check(study)
    assert _cell(study)["freshness"] == "current"
    assert _status(study.client)["status"] == "settled"


@pytest.mark.parametrize("component", ["evaluator", "resolver"])
def test_worker_with_older_code_does_not_sweep_backwards(retained_study, monkeypatch, component):
    study = retained_study
    publish_next_response(study)
    _check(study)
    swept = _status(study.client)
    assert swept["status"] == "settled"
    module, name = (
        (scientific_methods, "EVALUATOR_VERSION")
        if component == "evaluator"
        else (retained_execution, "RESOLVER_VERSION")
    )
    monkeypatch.setattr(module, name, getattr(module, name) - 1)
    _activate_plan(study.engine, study.catalogue, **study.plan, rationale="Changed plan")
    _check(study)
    assert _status(study.client) == swept
    assert claim_response(study.engine) is None


def test_system_leaves_work_pending_when_people_hold_450_queue_places(retained_study, release):
    study = retained_study
    publish_next_response(study)
    more_runs = _add_runs(study, study.experiment_id, DEVELOPMENT_SANDBOX_ID, 50)
    admitted = _recompute(
        study.client, study.experiment_id, {**study.selection, "run_ids": more_runs}
    )
    assert admitted.status_code == 202, admitted.text
    for _ in more_runs:
        publish_next_response(study)

    person_id, selection, _ = _titer_selection(
        study.client, study.engine, study.catalogue, runs=450
    )
    admitted = _recompute(study.client, person_id, selection)
    assert admitted.status_code == 202, admitted.text
    release()
    _check(study)
    _check(study)
    with Session(study.engine) as db:
        queued = dict(
            db.execute(
                select(Job.credential_kind, func.count())
                .where(Job.state == "queued", Job.kind == "response")
                .group_by(Job.credential_kind)
            )
            .tuples()
            .all()
        )
    assert queued == {"development": 450, "system": 50}
    assert _status(study.client)["pending_cells"] == 51


def test_system_share_includes_jobs_queued_for_an_earlier_generation(
    retained_study, monkeypatch, release
):
    study = retained_study
    original = publish_next_response(study)
    _another_study(study, DEVELOPMENT_SANDBOX_ID)
    monkeypatch.setattr(scientific_admission, "SYSTEM_QUEUE_SHARE", 1)

    release()
    _check(study)
    _activate_plan(study.engine, study.catalogue, **study.plan, rationale="Changed approval")
    _check(study)
    with Session(study.engine) as db:
        [queued] = db.scalars(select(Job).where(Job.state == "queued")).all()
        assert queued.credential_kind == "system"
        assert queued.id != original.job_id
    assert _status(study.client)["pending_cells"] == 2
    claim = claim_response(study.engine)
    assert claim is not None and claim.job_id == queued.id
    assert release_claim(study.engine, claim, "plan_changed") == "failed"

    _check(study)
    with Session(study.engine) as db:
        [queued] = db.scalars(select(Job).where(Job.state == "queued")).all()
        assert queued.id != claim.job_id


def test_bad_plan_and_the_kill_switch_block_readiness(retained_study, monkeypatch, capsys):
    study = retained_study
    publish_next_response(study)
    monkeypatch.setattr("app.services.pilot_catalogue_plans.PLAN_SCHEMA_VERSION", 3)
    _check(study)
    assert _status(study.client)["blocked_reason"] == "pilot_plan_stale"
    monkeypatch.setattr(workspace_readiness, "engine", study.engine)
    workspace_readiness.main()
    assert "System recompute blocked (pilot_plan_stale)" in capsys.readouterr().out

    monkeypatch.setattr("app.services.pilot_catalogue_plans.PLAN_SCHEMA_VERSION", 2)
    monkeypatch.setenv("FEATURE_RESPONSES_ENABLED", "false")
    _check(study)
    assert _status(study.client)["blocked_reason"] == "capability_disabled"

    monkeypatch.setenv("FEATURE_RESPONSES_ENABLED", "true")
    _check(study)
    status = _status(study.client)
    assert (status["status"], status["blocked_reason"]) == ("settled", None)


def test_input_failure_counts_without_holding_the_sweep_open(retained_study, release):
    study = retained_study
    publish_next_response(study)
    release()
    _check(study)
    claim = claim_response(study.engine)
    assert claim is not None
    assert (
        release_claim(study.engine, claim, "storage_refused", detail={"refusal": "input_limit"})
        == "failed"
    )
    _check(study)
    status = _status(study.client)
    assert (status["status"], status["pending_cells"], status["failed_cells"]) == ("settled", 0, 1)
    assert claim_response(study.engine) is None


def test_release_recomputes_completed_result_and_preserves_completion_pins(
    historical_study, release
):
    study = historical_study
    publish_next_response(study)
    snapshot = complete_retained_study(study)
    frozen = study.client.get(snapshot).json()
    before = _cell(study)
    _check(study)
    release()
    assert _cell(study)["freshness_reasons"] == ["method_changed"]

    _check(study)
    sweeping = _status(study.client)
    assert (sweeping["status"], sweeping["pending_experiments"], sweeping["pending_cells"]) == (
        "sweeping",
        1,
        1,
    )
    claim = claim_response(study.engine)
    assert claim is not None
    _check(study)
    assert _status(study.client)["status"] == "sweeping"
    publish_claimed_response(
        study.engine, claim, database_url=study.database_url, storage_root=study.root
    )
    _check(study)

    after = _cell(study)
    assert after["freshness"] == "current"
    assert after["analysis_result_id"] != before["analysis_result_id"]
    assert study.client.get(snapshot).json() == frozen
    change = after["value_change"]
    assert (change["previous_value"], change["new_value"], change["causes"]) == (
        2.0,
        3.5,
        ["release"],
    )
    assert _status(study.client) == {
        **sweeping,
        "status": "settled",
        "pending_cells": 0,
        "pending_experiments": 0,
    }
    with Session(study.engine) as db:
        job = db.get_one(Job, claim.job_id)
        receipt = db.get_one(CommandReceipt, job.receipt_id)
        audit = db.scalars(
            select(AuditLog).where(
                AuditLog.receipt_id == receipt.id,
                AuditLog.action == "create",
                AuditLog.target_type == "response_job",
            )
        ).one()
        assert job.credential_kind == "system"
        assert receipt.operation == "experiment.responses.system_refresh"
        assert (audit.actor, audit.principal_id, audit.workspace_id) == (
            "system",
            receipt.principal_id,
            DEVELOPMENT_SANDBOX_ID,
        )


@pytest.mark.usefixtures("pre_balance_manifest_schema")
def test_downgrade_discards_the_checkpoint_and_reupgrade_seeds_a_sweep(
    retained_study, guarded_database
):
    study = retained_study
    publish_next_response(study)
    _check(study)
    assert _status(study.client)["status"] == "settled"
    previous = _alembic(guarded_database, "downgrade", "response_values_20261206_01")
    assert previous.returncode == 0, previous.stderr
    with study.engine.connect() as connection:
        assert connection.scalar(text("SELECT to_regclass('system_recompute_state')")) is None
    current = _alembic(guarded_database, "upgrade", "head")
    assert current.returncode == 0, current.stderr
    assert (_status(study.client)["status"], _status(study.client)["generation"]) == (
        "sweeping",
        None,
    )
    assert _cell(study)["scalar"]["value"] == 2.0


@pytest.mark.core
@pytest.mark.usefixtures("pre_balance_manifest_schema")
def test_digest_migration_keeps_evidence_and_recomputes_legacy_results_once(
    retained_study, guarded_database
):
    study = retained_study
    publish_next_response(study)
    _check(study)
    original = _cell(study)
    assert original["freshness"] == "current"
    result_id = UUID(original["analysis_result_id"])
    with Session(study.engine) as db:
        result = db.get_one(AnalysisResult, result_id)
        evidence = result.scalar_outputs
        assert result.catalogue_digest and result.plan_approval_digest

    previous = _alembic(guarded_database, "downgrade", "system_recompute_20261206_01")
    assert previous.returncode == 0, previous.stderr
    with study.engine.connect() as connection:
        assert (
            connection.scalar(
                select(AnalysisResult.scalar_outputs).where(AnalysisResult.id == result_id)
            )
            == evidence
        )
    for _ in range(2):
        current = _alembic(guarded_database, "upgrade", "head")
        assert current.returncode == 0, current.stderr
        with Session(study.engine) as db:
            result = db.get_one(AnalysisResult, result_id)
            assert result.scalar_outputs == evidence
            assert result.catalogue_digest is None and result.plan_approval_digest is None
        stale = _cell(study)
        assert stale["freshness_reasons"] == ["catalogue_changed"]
        assert stale["scalar"] == original["scalar"]
        if _ == 0:
            previous = _alembic(guarded_database, "downgrade", "system_recompute_20261206_01")
            assert previous.returncode == 0, previous.stderr

    assert _status(study.client)["generation"] is None
    _activate_plan(study.engine, study.catalogue, **study.plan)
    _check(study)
    assert _status(study.client)["pending_cells"] == 1
    publish_next_response(study)
    _check(study)
    fresh = _cell(study)
    assert fresh["freshness"] == "current"
    assert fresh["scalar"] == original["scalar"]
    assert fresh["analysis_result_id"] != original["analysis_result_id"]
    with Session(study.engine) as db:
        result = db.get_one(AnalysisResult, UUID(fresh["analysis_result_id"]))
        assert result.catalogue_digest and result.plan_approval_digest
    assert _status(study.client)["status"] == "settled"
    _check(study)
    assert claim_response(study.engine) is None
