"""Response authoring, plan-gated recompute admission, cancellation and control against PostgreSQL."""

import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from time import sleep
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.core import capabilities
from app.core.auth import require_auth
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID
from app.db.test_database import reset_test_database
from app.main import app
from app.models.domain import (
    ActivePilotCataloguePlan,
    AuditLog,
    CommandReceipt,
    ExperimentChange,
    ExperimentResponseDefinition,
    ExperimentResponseSpecVersion,
    MeasurementType,
    PilotCatalogueRegistration,
    ResponseJob,
    ResponseJobAttempt,
    ResponseJobBatch,
    Run,
    Unit,
    UnitAlias,
)
from app.schemas.auth import Principal, WorkspaceAccess
from app.schemas.catalogue_readiness import PilotCataloguePlan
from app.services import scientific_admission
from app.services.scientific_admission import AdmissionRefused
from app.services.audit_context import AuditContext
from app.services.catalogue_readiness import catalogue_snapshot
from app.services.command_receipts import CommandContext, CommandRequest
from app.services.pilot_catalogue_plans import PlanRegistrationError, active_plan, register_pilot_plan
from app.services.response_jobs import cancel_job
from app.workers.process_identity import HostIdentity
from app.workers.response_control import (
    PUBLISHED,
    AttemptRefused,
    ResponseAttemptGuard,
    claim_next_attempt,
    final_attempt_fence,
    finalize_attempt,
    heartbeat_attempt,
    stop_registered_backend,
)

pytestmark = pytest.mark.integration
BACKEND_ROOT = Path(__file__).resolve().parents[1]
HOST = HostIdentity(boot_id=uuid4(), pid_namespace_inode=4026531836, service_instance_id=uuid4())


@pytest.fixture
def responses(guarded_database, monkeypatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    monkeypatch.setenv("FEATURE_PLANNING_ENABLED", "true")
    monkeypatch.setenv("FEATURE_RESPONSES_ENABLED", "true")
    monkeypatch.setattr(capabilities, "IMPLEMENTED_CAPABILITIES", frozenset({"planning", "responses"}))
    monkeypatch.setenv("COMMAND_LOCK_TIMEOUT_MS", "500")
    monkeypatch.setenv("COMMAND_STATEMENT_TIMEOUT_MS", "5000")
    engine = create_engine(guarded_database.database_url)
    with Session(engine) as db:
        seed_development(db)
        unit = Unit(id=uuid4(), symbol="g/L-synthetic", name="synthetic grams per litre", unit_type="test")
        db.add(unit)
        db.flush()
        metric = MeasurementType(
            id=uuid4(), code="synthetic_titer", name="Synthetic titer", data_type="numeric",
            default_unit_id=unit.id, is_active=True, is_reviewed=True, current_version=1,
        )
        db.add(metric)
        db.commit()
        catalogue = dict(unit_id=unit.id, metric_id=metric.id)
    actor = Principal(
        id=DEVELOPER_USER_ID, display_name="Developer", principal_type="user", roles=["scientist"],
        active_workspace=WorkspaceAccess(
            id=DEVELOPMENT_SANDBOX_ID, slug="development-sandbox", name="Sandbox", role="scientist"
        ),
    )
    app.dependency_overrides[require_auth] = lambda: actor
    try:
        with TestClient(app) as client:
            yield client, engine, actor, catalogue
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def _plan(db, catalogue, **overrides) -> PilotCataloguePlan:
    metrics = db.scalars(select(MeasurementType).order_by(MeasurementType.id)).all()
    units = db.scalars(select(Unit).order_by(Unit.id)).all()
    aliases = db.scalars(select(UnitAlias).order_by(UnitAlias.id)).all()
    approval = {
        "metric_id": catalogue["metric_id"], "canonical_unit_id": catalogue["unit_id"],
        "dimensionless": False, "source_unit_ids": [], "rationale": "Explicit synthetic fixture",
        **overrides,
    }
    return PilotCataloguePlan(
        schema_version=1,
        expected_catalogue_digest=catalogue_snapshot(metrics, units, aliases)["catalogue_digest"],
        reviewer="Synthetic fixture reviewer (not a pilot approval)",
        reviewed_at=datetime(2026, 9, 5, tzinfo=timezone.utc),
        metrics=[approval],
    )


def _activate_plan(engine, catalogue) -> UUID:
    with Session(engine) as db:
        registration, report = register_pilot_plan(
            db, plan=_plan(db, catalogue), operator="test-operator", activate=True
        )
        assert report["ready"], report["issues"]
        db.commit()
        return registration.id


def _spec(catalogue, method="max:v1"):
    return {
        "input": {"metric_id": str(catalogue["metric_id"]), "source_kind": "measurements"},
        "calculation": {"method": method},
        "output": {"unit_id": str(catalogue["unit_id"])},
    }


def _experiment_with_runs(client, engine, *, runs=2):
    created = client.post(
        "/api/experiments", headers={"Idempotency-Key": str(uuid4())},
        json={"name": "Titer study", "experiment_type": "optimization"},
    )
    assert created.status_code == 201, created.text
    experiment_id = UUID(created.json()["result"]["id"])
    with Session(engine) as db:
        rows = [
            Run(id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, experiment_id=experiment_id,
                name=f"Home {index}", status="completed")
            for index in range(runs)
        ]
        foreign = Run(id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, name="Unhomed", status="completed")
        db.add_all([*rows, foreign])
        db.commit()
        return experiment_id, [row.id for row in rows], foreign.id


def _etag(client, experiment_id):
    return client.get(f"/api/experiments/{experiment_id}").headers["ETag"]


def _put_responses(client, experiment_id, body, *, key=None, etag=None):
    return client.put(
        f"/api/experiments/{experiment_id}/responses", json=body,
        headers={"Idempotency-Key": key or str(uuid4()), "If-Match": etag or _etag(client, experiment_id)},
    )


def _recompute(client, experiment_id, body, *, key=None, etag=None, headers=None):
    request_headers = {"Idempotency-Key": key or str(uuid4())}
    if etag is not False:
        request_headers["If-Match"] = etag or _etag(client, experiment_id)
    return client.post(
        f"/api/experiments/{experiment_id}/responses/recompute", json=body,
        headers={**request_headers, **(headers or {})},
    )


def _versions(client, experiment_id):
    listed = client.get(f"/api/experiments/{experiment_id}/responses")
    assert listed.status_code == 200, listed.text
    return {row["label"]: row for row in listed.json()["responses"]}


def _counts(engine):
    with Session(engine) as db:
        return tuple(db.query(model).count() for model in (ResponseJobBatch, ResponseJob, CommandReceipt, AuditLog))


def test_response_authoring_pins_versions_enforces_one_primary_and_moves_the_right_counters(responses):
    client, engine, _, catalogue = responses
    experiment_id, _, _ = _experiment_with_runs(client, engine)
    detail = client.get(f"/api/experiments/{experiment_id}").json()
    assert (detail["record_revision"], detail["context_revision"]) == ("1", "1")
    body = {"responses": [
        {"label": "Titer", "position": 1, "is_primary": True, "objective": "maximize", "spec": _spec(catalogue)},
        {"label": "Floor", "position": 2, "objective": "target", "target_value": "1.5", "spec": _spec(catalogue, "min:v1")},
    ]}
    original_etag = _etag(client, experiment_id)
    first = _put_responses(client, experiment_id, body, key="responses-create", etag=original_etag)
    assert first.status_code == 200, first.text
    assert first.json()["result"] == {"kind": "experiment", "id": str(experiment_id), "record_revision": "2", "context_revision": "2"}
    replay = _put_responses(client, experiment_id, body, key="responses-create", etag=original_etag)
    assert replay.json() == first.json() and replay.headers["Command-Replayed"] == "true"
    versions = _versions(client, experiment_id)
    assert versions["Titer"]["is_primary"] and versions["Titer"]["active_spec"]["version"] == 1
    assert versions["Floor"]["target_value"] == "1.5"
    assert versions["Titer"]["active_spec"]["spec"]["selection"]["quality"] == ["good"]
    titer_id = versions["Titer"]["id"]
    relabel = _put_responses(client, experiment_id, {"responses": [{"id": titer_id, "label": "Titer (day 14)"}]})
    assert relabel.status_code == 200, relabel.text
    assert (relabel.json()["result"]["record_revision"], relabel.json()["result"]["context_revision"]) == ("3", "2")
    assert _versions(client, experiment_id)["Titer (day 14)"]["active_spec"]["version"] == 1
    respec = _put_responses(client, experiment_id, {"responses": [{"id": titer_id, "spec": _spec(catalogue, "last:v1")}]})
    assert respec.status_code == 200, respec.text
    assert (respec.json()["result"]["record_revision"], respec.json()["result"]["context_revision"]) == ("4", "3")
    respec_read = _versions(client, experiment_id)["Titer (day 14)"]["active_spec"]
    assert (respec_read["version"], respec_read["method"]) == (2, "last:v1")
    noop = _put_responses(client, experiment_id, {"responses": [{"id": titer_id, "spec": _spec(catalogue, "last:v1")}]})
    assert noop.status_code == 200 and noop.json()["result"]["record_revision"] == "4"
    two_primaries = _put_responses(client, experiment_id, {"responses": [{"id": versions["Floor"]["id"], "is_primary": True}]})
    assert two_primaries.status_code == 422
    assert two_primaries.json()["detail"]["errors"] == [{"pointer": "/responses", "code": "multiple_primary_responses"}]
    orphaning = _put_responses(client, experiment_id, {"responses": [{"id": titer_id, "retire": True}]})
    assert orphaning.status_code == 422
    assert orphaning.json()["detail"]["errors"][0]["code"] == "primary_response_required"
    swap = _put_responses(client, experiment_id, {"responses": [
        {"id": titer_id, "retire": True}, {"id": versions["Floor"]["id"], "is_primary": True},
    ]})
    assert swap.status_code == 200, swap.text
    remaining = _versions(client, experiment_id)
    assert set(remaining) == {"Floor"} and remaining["Floor"]["is_primary"]
    with Session(engine) as db:
        assert db.query(ExperimentResponseSpecVersion).count() == 3
        with pytest.raises(IntegrityError, match="immutable"):
            db.execute(text("UPDATE experiment_response_spec_versions SET spec = '{}'::jsonb"))
        db.rollback()
        assert db.query(ExperimentChange).filter_by(experiment_id=experiment_id).count() == 5


def test_recompute_needs_an_active_current_plan_and_eligible_selection_then_queues_all_or_nothing(responses):
    client, engine, _, catalogue = responses
    experiment_id, run_ids, unhomed = _experiment_with_runs(client, engine)
    created = _put_responses(client, experiment_id, {"responses": [
        {"label": "Titer", "position": 1, "is_primary": True, "spec": _spec(catalogue)},
    ]})
    assert created.status_code == 200, created.text
    version_id = _versions(client, experiment_id)["Titer"]["active_spec"]["id"]
    selection = {"run_ids": [str(run) for run in run_ids], "spec_version_ids": [version_id]}
    inactive = _recompute(client, experiment_id, selection)
    assert inactive.status_code == 409 and inactive.json()["detail"]["code"] == "pilot_plan_inactive"
    registration_id = _activate_plan(engine, catalogue)
    foreign = _recompute(client, experiment_id, {**selection, "run_ids": [str(unhomed)]})
    assert foreign.status_code == 409
    assert foreign.json()["detail"]["errors"] == [{"pointer": "/run_ids/0", "code": "run_not_in_study"}]
    hidden = _recompute(client, experiment_id, {**selection, "run_ids": [str(uuid4())]})
    assert hidden.status_code == 404
    assert _recompute(client, experiment_id, selection, etag=False).status_code == 428
    stale = _recompute(client, experiment_id, selection, etag='"experiment:%s:1"' % experiment_id)
    assert stale.status_code == 412 and stale.json()["detail"]["code"] == "precondition_failed"
    before = _counts(engine)
    admitted = _recompute(client, experiment_id, selection, key="recompute-01")
    assert admitted.status_code == 202, admitted.text
    result = admitted.json()["result"]
    assert result["kind"] == "response_job_batch" and result["record_revision"] == "2"
    assert admitted.headers["Command-Receipt-ID"]
    assert _counts(engine) == (before[0] + 1, before[1] + 2, before[2] + 1, before[3] + 1)
    replay = _recompute(client, experiment_id, selection, key="recompute-01")
    assert replay.status_code == 202 and replay.json() == admitted.json()
    assert replay.headers["Command-Replayed"] == "true"
    assert _counts(engine)[:2] == (before[0] + 1, before[1] + 2)
    mismatch = _recompute(client, experiment_id, {**selection, "run_ids": selection["run_ids"][:1]}, key="recompute-01")
    assert mismatch.status_code == 409 and mismatch.json()["detail"]["code"] == "idempotency_key_mismatch"
    listed = client.get(f"/api/experiments/{experiment_id}/response-jobs?batch_id={result['id']}")
    assert listed.status_code == 200 and listed.json()["total"] == 2
    job = listed.json()["jobs"][0]
    assert job["state"] == "queued" and job["etag"] == f'"response_job:{job["id"]}:0"'
    assert not {"backend_pid", "child_pid", "host_boot_id", "token", "api_key_fingerprint"} & set(job)
    detail = client.get(f"/api/response-jobs/{job['id']}")
    assert detail.headers["ETag"] == job["etag"] and detail.headers["Cache-Control"] == "private, no-store"
    with Session(engine) as db:
        stored = db.get(ResponseJob, UUID(job["id"]))
        assert stored.plan_registration_id == registration_id and stored.credential_kind == "development"
        assert db.query(ExperimentChange).filter_by(experiment_id=experiment_id).count() == 2
    respec = _put_responses(client, experiment_id, {"responses": [
        {"id": _versions(client, experiment_id)["Titer"]["id"], "spec": _spec(catalogue, "min:v1")},
    ]})
    assert respec.status_code == 200, respec.text
    stale_version = _recompute(client, experiment_id, selection)
    assert stale_version.status_code == 409
    assert stale_version.json()["detail"]["errors"] == [{"pointer": "/spec_version_ids/0", "code": "response_version_stale"}]


def test_queue_capacity_refuses_the_whole_request_and_plan_coverage_is_checked_per_version(responses, monkeypatch):
    client, engine, _, catalogue = responses
    experiment_id, run_ids, _ = _experiment_with_runs(client, engine, runs=3)
    _activate_plan(engine, catalogue)
    other_unit_id = uuid4()
    with Session(engine) as db:
        db.add(Unit(id=other_unit_id, symbol="mg/L-synthetic", name="synthetic milligrams", unit_type="test"))
        db.commit()
    unapproved = {**_spec(catalogue), "output": {"unit_id": str(other_unit_id)}}
    _activate_plan(engine, catalogue)
    created = _put_responses(client, experiment_id, {"responses": [
        {"label": "Titer", "position": 1, "is_primary": True, "spec": _spec(catalogue)},
        {"label": "Other unit", "position": 2, "spec": unapproved},
    ]})
    assert created.status_code == 200, created.text
    versions = _versions(client, experiment_id)
    approved, unapproved_version = versions["Titer"]["active_spec"]["id"], versions["Other unit"]["active_spec"]["id"]
    runs = [str(run) for run in run_ids]
    refused = _recompute(client, experiment_id, {"run_ids": runs, "spec_version_ids": [approved, unapproved_version]})
    assert refused.status_code == 409
    assert refused.json()["detail"]["errors"] == [{"pointer": "/spec_version_ids/1", "code": "output_conversion_not_approved"}]
    monkeypatch.setattr(scientific_admission, "QUEUE_LIMIT_PER_WORKSPACE", 2)
    before = _counts(engine)
    too_many = _recompute(client, experiment_id, {"run_ids": runs, "spec_version_ids": [approved]})
    assert too_many.status_code == 409
    assert too_many.json()["detail"] == {
        "code": "queue_capacity_exceeded", "queued": 0, "available": 2, "requested": 3,
        "instruction": "select fewer runs or responses",
    }
    assert _counts(engine)[:2] == before[:2]
    partial = _recompute(client, experiment_id, {"run_ids": runs[:2], "spec_version_ids": [approved]})
    assert partial.status_code == 202, partial.text
    exhausted = _recompute(client, experiment_id, {"run_ids": runs[2:], "spec_version_ids": [approved]})
    assert exhausted.status_code == 409 and exhausted.json()["detail"]["available"] == 0


def test_cancellation_uses_the_job_etag_is_a_terminal_noop_and_survives_a_disabled_feature(responses, monkeypatch):
    client, engine, _, catalogue = responses
    experiment_id, run_ids, _ = _experiment_with_runs(client, engine)
    _activate_plan(engine, catalogue)
    _put_responses(client, experiment_id, {"responses": [{"label": "Titer", "position": 1, "is_primary": True, "spec": _spec(catalogue)}]})
    version_id = _versions(client, experiment_id)["Titer"]["active_spec"]["id"]
    admitted = _recompute(client, experiment_id, {"run_ids": [str(run) for run in run_ids], "spec_version_ids": [version_id]})
    assert admitted.status_code == 202, admitted.text
    jobs = client.get(f"/api/experiments/{experiment_id}/response-jobs").json()["jobs"]
    first, second = jobs[0], jobs[1]
    cancel = lambda job, etag, key=None: client.post(  # noqa: E731
        f"/api/response-jobs/{job['id']}/cancel",
        headers={"Idempotency-Key": key or str(uuid4()), **({"If-Match": etag} if etag else {})},
    )
    assert cancel(first, None).status_code == 428
    stale = cancel(first, f'"response_job:{first["id"]}:7"')
    assert stale.status_code == 412 and stale.json()["detail"]["etag"] == first["etag"]
    audits = _counts(engine)[3]
    cancelled = cancel(first, first["etag"], key="cancel-01")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["result"] == {"kind": "response_job", "id": first["id"], "record_revision": None, "context_revision": None, "control_revision": "1"}
    assert cancel(first, first["etag"], key="cancel-01").json() == cancelled.json()
    detail = client.get(f"/api/response-jobs/{first['id']}").json()
    assert detail["state"] == "cancelled" and detail["cancel_requested_at"] and detail["finished_at"]
    assert _counts(engine)[3] == audits + 1
    again = cancel(first, detail["etag"])
    assert again.status_code == 200 and again.json()["result"]["control_revision"] == "1"
    assert _counts(engine)[3] == audits + 1
    monkeypatch.setenv("FEATURE_RESPONSES_ENABLED", "false")
    disabled = _recompute(client, experiment_id, {"run_ids": [str(run_ids[0])], "spec_version_ids": [version_id]})
    assert disabled.status_code == 404 and disabled.json()["detail"]["code"] == "capability_unavailable"
    still = cancel(second, second["etag"])
    assert still.status_code == 200, still.text
    assert client.get(f"/api/response-jobs/{second['id']}").json()["state"] == "cancelled"
    assert client.get(f"/api/experiments/{experiment_id}/responses").status_code == 200
    with Session(engine) as db:
        with pytest.raises(IntegrityError, match="terminal"):
            db.execute(text("UPDATE response_jobs SET state = 'queued', control_revision = control_revision + 1, finished_at = NULL, cancel_requested_at = NULL"))
        db.rollback()
        with pytest.raises(IntegrityError, match="request identity is immutable"):
            db.execute(text("UPDATE response_jobs SET run_id = :run, control_revision = control_revision + 1 WHERE state = 'cancelled'"), {"run": uuid4()})
        db.rollback()


def test_catalogue_change_stales_the_registered_plan_until_a_fresh_registration_is_activated(responses):
    client, engine, _, catalogue = responses
    experiment_id, run_ids, _ = _experiment_with_runs(client, engine)
    first_registration = _activate_plan(engine, catalogue)
    with Session(engine) as db:
        assert active_plan(db).registration.id == first_registration
        repeated, _ = register_pilot_plan(db, plan=_plan(db, catalogue), operator="test-operator", activate=True)
        assert repeated.id == first_registration
        assert db.query(PilotCatalogueRegistration).count() == 1
        with pytest.raises(PlanRegistrationError) as caught:
            register_pilot_plan(db, plan=_plan(db, catalogue, source_unit_ids=[uuid4()]), operator="test-operator", activate=False)
        assert {issue["code"] for issue in caught.value.report["issues"]} == {"unit_missing"}
        db.rollback()
        db.execute(text("UPDATE units SET name = 'renamed after review' WHERE id = :id"), {"id": catalogue["unit_id"]})
        db.commit()
    _put_responses(client, experiment_id, {"responses": [{"label": "Titer", "position": 1, "is_primary": True, "spec": _spec(catalogue)}]})
    version_id = _versions(client, experiment_id)["Titer"]["active_spec"]["id"]
    selection = {"run_ids": [str(run_ids[0])], "spec_version_ids": [version_id]}
    stale = _recompute(client, experiment_id, selection)
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "pilot_plan_stale"
    fresh = _activate_plan(engine, catalogue)
    assert fresh != first_registration
    with Session(engine) as db:
        assert db.get(ActivePilotCataloguePlan, 1).control_revision == 2
        with pytest.raises(IntegrityError, match="immutable"):
            db.execute(text("UPDATE pilot_catalogue_registrations SET reviewer = 'edited'"))
        db.rollback()
        with pytest.raises(IntegrityError, match="advance by one"):
            db.execute(text("UPDATE active_pilot_catalogue_plan SET registration_id = NULL"))
        db.rollback()
    assert _recompute(client, experiment_id, selection).status_code == 202


def test_operator_command_registers_and_activates_only_a_valid_plan(responses, guarded_database, tmp_path):
    client, engine, _, catalogue = responses
    with Session(engine) as db:
        plan = _plan(db, catalogue)
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(plan.model_dump_json())

    def command(*arguments):
        return subprocess.run(
            [sys.executable, "-m", "app.db.pilot_catalogue", *arguments], cwd=BACKEND_ROOT,
            env=guarded_database.child_environment(), capture_output=True, text=True, check=False,
        )

    inspected = command("--plan", str(plan_path))
    assert inspected.returncode == 0, inspected.stderr
    assert json.loads(inspected.stdout)["ready"] is True
    refused = command("--plan", str(plan_path), "--activate")
    assert refused.returncode == 2 and "--actor" in refused.stderr
    activated = command("--plan", str(plan_path), "--activate", "--actor", "Operator test")
    assert activated.returncode == 0, activated.stderr
    report = json.loads(activated.stdout)
    assert report["registered"] and report["activated"] and "definitions" not in report
    with Session(engine) as db:
        registration = db.get(PilotCatalogueRegistration, UUID(report["registration_id"]))
        assert registration.operator_actor == "Operator test"
        audit = db.get(AuditLog, registration.audit_log_id)
        assert audit.target_type == "pilot_catalogue_plan" and audit.workspace_id is None
        assert active_plan(db).registration.id == registration.id
    broken = plan.model_copy(update={"expected_catalogue_digest": "0" * 64})
    plan_path.write_text(broken.model_dump_json())
    rejected = command("--plan", str(plan_path), "--register", "--actor", "Operator test")
    assert rejected.returncode == 1
    assert json.loads(rejected.stdout)["registered"] is False
    with Session(engine) as db:
        assert db.query(PilotCatalogueRegistration).count() == 1


def _queued_jobs(client, engine, catalogue, *, runs):
    experiment_id, run_ids, _ = _experiment_with_runs(client, engine, runs=runs)
    _activate_plan(engine, catalogue)
    _put_responses(client, experiment_id, {"responses": [{"label": "Titer", "position": 1, "is_primary": True, "spec": _spec(catalogue)}]})
    version_id = _versions(client, experiment_id)["Titer"]["active_spec"]["id"]
    admitted = _recompute(client, experiment_id, {"run_ids": [str(run) for run in run_ids], "spec_version_ids": [version_id]})
    assert admitted.status_code == 202, admitted.text
    return experiment_id


def _claim(db, **overrides):
    return claim_next_attempt(db, host=HOST, supervisor_pid=4242, supervisor_start_ticks=1, **overrides)


def test_claims_respect_slots_fence_heartbeats_and_route_failures_to_retry_or_terminal(responses, monkeypatch):
    client, engine, actor, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=3)
    monkeypatch.setattr(scientific_admission, "ACTIVE_LIMIT_PER_WORKSPACE", 2)
    with Session(engine) as db:
        first, second = _claim(db, lease_seconds=60), _claim(db, lease_seconds=60)
        assert first is not None and second is not None and first.job_id != second.job_id
        assert _claim(db) is None
        assert first.wall_deadline_at - first.claimed_at == timedelta(seconds=600)
        assert heartbeat_attempt(db, first)
        stale = first.__class__.from_dict({**first.as_dict(), "token": str(uuid4())})
        assert not heartbeat_attempt(db, stale)
        with pytest.raises(IntegrityError, match="identity is immutable"):
            db.execute(text("UPDATE response_job_attempts SET token = :token WHERE id = :id"), {"token": uuid4(), "id": first.attempt_id})
        db.rollback()
        context = CommandContext(
            receipt_id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, actor=actor, audit=AuditContext.test("tester"),
            request=CommandRequest(operation="response_job.cancel", idempotency_key="k" * 8, path={}, body={},
                                   precondition=f'"response_job:{first.job_id}:1"'),
        )
        cancel_job(db, context, first.job_id)
        db.commit()
        assert not heartbeat_attempt(db, first)
        guard = ResponseAttemptGuard(engine, first, stop=__import__("threading").Event(), wall_deadline_monotonic=1e12)
        with pytest.raises(AttemptRefused, match="cancelled"):
            guard.fence_publication(db)
        db.rollback()
        finalize = lambda claimed, code, exited, token=None: finalize_attempt(  # noqa: E731
            db, job_id=claimed.job_id, attempt_id=claimed.attempt_id, token=token or claimed.token,
            code=code, exit_confirmed=exited, backend_confirmed=True, actor_name="test",
        )
        assert finalize(first, "cancelled", True, token=uuid4()) is None
        assert db.get(ResponseJob, first.job_id).state == "running"
        assert finalize(first, "cancelled", True) == "cancelled"
        db.commit()
        third = _claim(db, lease_seconds=60)
        assert third is not None
        # A retryable failure without exit proof keeps the job running and the slot occupied.
        assert finalize(third, "lease_expired", False) == "running"
        db.commit()
        assert _claim(db) is None
        assert finalize(third, "lease_expired", True) == "queued"
        db.commit()
        for expected in ("queued", "failed"):
            third = _claim(db, lease_seconds=60)
            assert third is not None
            assert finalize(third, "lease_expired", True) == expected
            db.commit()
        job = db.get(ResponseJob, third.job_id)
        assert (job.state, job.failure_code, job.attempt_count) == ("failed", "lease_expired", 3)
        assert db.query(ResponseJobAttempt).filter_by(job_id=job.id, released_at=None).count() == 0
        assert finalize(second, "internal_error", True) == "failed"
        db.commit()
        assert db.get(ResponseJob, second.job_id).attempt_count == 1


def test_populated_upgrade_installs_only_the_empty_control_row_and_keeps_history(guarded_database):
    target = guarded_database.for_sibling_database(f"{guarded_database.target.database}_responses")
    reset_test_database(target)
    engine = create_engine(target.migration_database_url)
    ids = {name: uuid4() for name in ("workspace", "experiment", "run", "analysis")}

    def alembic(*arguments):
        return subprocess.run([sys.executable, "-m", "alembic", *arguments], cwd=BACKEND_ROOT,
                              env=target.child_environment(), capture_output=True, text=True, check=False)

    try:
        previous = alembic("upgrade", "retained_inputs_20260905_01")
        assert previous.returncode == 0, previous.stderr
        with engine.begin() as connection:
            connection.execute(text("INSERT INTO workspaces (id,slug,name) VALUES (:workspace,'responses','Upgrade')"), ids)
            connection.execute(text("INSERT INTO experiments (id,workspace_id,name,status,experiment_type) VALUES (:experiment,:workspace,'Historic','active','unknown')"), ids)
            connection.execute(text("INSERT INTO runs (id,workspace_id,experiment_id,name) VALUES (:run,:workspace,:experiment,'Run')"), ids)
            connection.execute(text("INSERT INTO analysis_runs (id,workspace_id,run_id,analysis_type,method_version) VALUES (:analysis,:workspace,:run,'growth_rate','legacy:v1')"), ids)
        upgrade = alembic("upgrade", "head")
        assert upgrade.returncode == 0, upgrade.stderr
        check = alembic("check")
        assert check.returncode == 0, check.stdout + check.stderr
        with engine.connect() as connection:
            assert connection.execute(text("SELECT registration_id, control_revision FROM active_pilot_catalogue_plan")).all() == [(None, 0)]
            assert connection.execute(text("SELECT count(*) FROM pilot_catalogue_registrations")).scalar_one() == 0
            assert connection.execute(text("SELECT status, experiment_type FROM experiments")).all() == [("active", "unknown")]
            assert connection.execute(text("SELECT count(*) FROM analysis_runs")).scalar_one() == 1
            assert connection.execute(text("SELECT count(*) FROM response_jobs")).scalar_one() == 0
            target_types = connection.execute(text("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'audit_logs_target_type_check' AND conrelid = 'public.audit_logs'::regclass")).scalar_one()
            assert "'response_job'" in target_types and "'pilot_catalogue_plan'" in target_types
    finally:
        engine.dispose()


def test_result_pointer_guard_rejects_mismatched_execution_and_older_evidence(responses):
    client, engine, _, catalogue = responses
    experiment_id = _queued_jobs(client, engine, catalogue, runs=1)
    with Session(engine) as db:
        job = db.query(ResponseJob).filter_by(experiment_id=experiment_id).one()
        definition = db.get(ExperimentResponseDefinition, job.response_id)
        insert = text("""
            INSERT INTO experiment_response_results (workspace_id, experiment_id, response_id, run_id,
                spec_version_id, spec_version, analysis_run_id, analysis_result_id, input_manifest_id, job_id,
                method, implementation_digest, run_data_revision, catalogue_epoch, plan_registration_id, plan_digest)
            VALUES (:workspace, :experiment, :response, :run, :version, :version_number, :analysis, :result,
                    :manifest, :job, 'max:v1', :digest, 0, 0, :plan, :digest)
        """)
        values = dict(workspace=job.workspace_id, experiment=experiment_id, response=definition.id, run=job.run_id,
                      version=job.spec_version_id, version_number=2, analysis=uuid4(), result=uuid4(),
                      manifest=uuid4(), job=job.id, digest="a" * 64, plan=job.plan_registration_id)
        with pytest.raises(IntegrityError, match="does not match its execution"):
            db.execute(insert, values)
        db.rollback()
        with pytest.raises(IntegrityError, match="does not match its execution"):
            db.execute(insert, {**values, "version_number": 1})
        db.rollback()
        db.execute(text("UPDATE experiment_response_definitions SET is_primary = false WHERE id = :response"), values)
        with pytest.raises(IntegrityError, match="exactly one active primary"):
            db.commit()
        db.rollback()


def test_final_fence_and_publication_fence_expire_at_database_wall_time(responses):
    client, engine, _, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=1)
    with Session(engine) as db:
        claimed = _claim(db, lease_seconds=60, wall_deadline_seconds=2, sql_deadline_seconds=1)
        assert final_attempt_fence(db, claimed.attempt_id, claimed.token)
        assert not final_attempt_fence(db, claimed.attempt_id, uuid4())
        db.commit()
        sleep(2.1)
        assert not final_attempt_fence(db, claimed.attempt_id, claimed.token)
        guard = ResponseAttemptGuard(engine, claimed, stop=__import__("threading").Event(), wall_deadline_monotonic=1e12)
        with pytest.raises(AttemptRefused, match="deadline_exceeded"):
            guard.fence_publication(db)
        db.rollback()


def test_sql_deadline_is_enforced_at_checkpoints_and_by_independent_backend_termination(responses):
    from threading import Event, Thread
    from time import monotonic

    from app.workers.response_watchdog import ResponseWatchdog

    client, engine, _, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=1)
    with Session(engine) as db:
        claimed = _claim(db, lease_seconds=60, sql_deadline_seconds=1)
    guard = ResponseAttemptGuard(engine, claimed, stop=Event(), wall_deadline_monotonic=monotonic() + 60,
                                 sql_deadline_monotonic=monotonic() + 1)
    outcome = {}
    with engine.connect() as connection:
        guard.register_backend(connection)
        with Session(engine) as db:
            attempt = db.get(ResponseJobAttempt, claimed.attempt_id)
            assert attempt.backend_pid and attempt.backend_application_name == f"fermplot-response:{claimed.attempt_id}"
            db.expunge(attempt)

        def sleep_in_database():
            try:
                connection.execute(text("SELECT pg_sleep(20)"))
            except DBAPIError as exc:
                outcome["sqlstate"] = exc.orig.sqlstate

        worker = Thread(target=sleep_in_database)
        worker.start()
        sleep(1.2)
        with pytest.raises(AttemptRefused, match="sql_deadline_exceeded"):
            guard.check_active()
        assert ResponseWatchdog(engine, host=HOST).run_once() == 0
        worker.join(timeout=10)
        assert outcome["sqlstate"] == "57014"
        with Session(engine) as db:
            assert db.execute(text("SELECT count(*) FROM pg_stat_activity WHERE application_name = :name"),
                              {"name": attempt.backend_application_name}).scalar_one() == 0
            assert stop_registered_backend(db, attempt, terminate=True) is True
            row = db.get(ResponseJobAttempt, claimed.attempt_id)
            assert row.finished_at is None and row.released_at is None
    guard.clear_backend()
    guard.check_active()


def test_heartbeat_cannot_renew_a_lease_that_expires_while_waiting_for_its_row(responses):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from time import monotonic

    client, engine, _, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=1)
    with Session(engine) as db:
        claimed = _claim(db, lease_seconds=1)
        original_lease = db.get(ResponseJobAttempt, claimed.attempt_id).lease_expires_at
    ready = Event()
    identity = {}
    def renew():
        with Session(engine) as db:
            identity["pid"] = db.scalar(text("SELECT pg_backend_pid()"))
            ready.set()
            return heartbeat_attempt(db, claimed)
    with Session(engine) as blocker:
        blocker.execute(select(ResponseJobAttempt).where(ResponseJobAttempt.id == claimed.attempt_id).with_for_update()).scalar_one()
        with ThreadPoolExecutor(max_workers=1) as workers:
            future = workers.submit(renew)
            assert ready.wait(1)
            deadline = monotonic() + 1
            with Session(engine) as observer:
                while not observer.scalar(text("SELECT cardinality(pg_blocking_pids(:pid)) > 0"), identity):
                    assert monotonic() < deadline
                    sleep(0.01)
            sleep(max(0, (original_lease - datetime.now(timezone.utc)).total_seconds()) + 0.1)
            blocker.commit()
            assert future.result(timeout=5) is False
    with Session(engine) as db:
        assert db.get(ResponseJobAttempt, claimed.attempt_id).lease_expires_at == original_lease


def test_preparation_admission_serialises_one_principal_across_workspaces(responses, guarded_database, monkeypatch):
    from app.db.seeds.workspaces import COMPANY_HISTORY_ID
    from app.services.scientific_admission import admit_preparation
    from tests.postgres_session_barrier import PostgresSessionBarrier, SessionStep

    client, engine, actor, _ = responses
    monkeypatch.setitem(scientific_admission.PREPARATION_CONCURRENT_LIMITS, "principal", 1)
    steps = [SessionStep("first", "admit"), SessionStep("second", "blocked"),
             SessionStep("first", "commit"), SessionStep("second", "refused")]
    with PostgresSessionBarrier(engine, session_names=["first", "second"], steps=steps, timeout_seconds=0.2) as barrier:
        barrier.step("first", "admit", lambda db: admit_preparation(
            db, workspace_id=DEVELOPMENT_SANDBOX_ID, principal_id=actor.id, ttl_seconds=60))

        def blocked(db):
            with pytest.raises(DBAPIError) as caught:
                admit_preparation(db, workspace_id=COMPANY_HISTORY_ID, principal_id=actor.id, ttl_seconds=60)
            assert caught.value.orig.sqlstate in {"55P03", "57014"}
            db.rollback()

        barrier.step("second", "blocked", blocked)
        barrier.step("first", "commit", lambda db: db.commit())

        def refused(db):
            with pytest.raises(AdmissionRefused) as caught:
                admit_preparation(db, workspace_id=COMPANY_HISTORY_ID, principal_id=actor.id, ttl_seconds=60)
            assert caught.value.detail == {"code": "preparation_concurrency_exceeded", "scope": "principal", "limit": 1}
            db.rollback()

        barrier.step("second", "refused", refused)


def test_watchdog_reloads_backend_registered_between_discovery_and_child_exit(responses, monkeypatch):
    from threading import Event
    from time import monotonic
    from types import SimpleNamespace

    from app.workers import response_watchdog
    from app.workers.response_control import record_child_identity

    client, engine, _, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=1)
    with Session(engine) as db:
        claimed = _claim(db, lease_seconds=60)
        assert record_child_identity(db, claimed, child_pid=4242, child_start_ticks=1)
        discovered = db.get(ResponseJobAttempt, claimed.attempt_id)
        db.expunge(discovered)
    assert discovered.backend_pid is None
    discovered.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    guard = ResponseAttemptGuard(engine, claimed, stop=Event(), wall_deadline_monotonic=monotonic() + 600,
                                 sql_deadline_monotonic=monotonic() + 300)
    with engine.connect() as connection:
        identity = {}
        def terminate(**kwargs):
            guard.register_backend(connection)
            with Session(engine) as db:
                registered = db.get(ResponseJobAttempt, claimed.attempt_id)
                identity.update(pid=registered.backend_pid, started=registered.backend_start,
                                name=registered.backend_application_name)
            return True
        handle = SimpleNamespace(terminate=terminate, close=lambda: None)
        monkeypatch.setattr(response_watchdog.ChildHandle, "open", lambda *args: handle)
        monkeypatch.setattr(response_watchdog, "supervisor_alive", lambda *args: False)
        original_finalize = response_watchdog.finalize_attempt
        def prove_absence(db, **kwargs):
            assert identity["pid"] is not None
            assert db.execute(text("SELECT count(*) FROM pg_stat_activity WHERE pid=:pid AND backend_start=:started AND application_name=:name"),
                              identity).scalar_one() == 0
            return original_finalize(db, **kwargs)
        monkeypatch.setattr(response_watchdog, "finalize_attempt", prove_absence)
        assert response_watchdog.ResponseWatchdog(engine, host=HOST)._recover(discovered)
        with Session(engine) as db:
            final = db.get(ResponseJobAttempt, claimed.attempt_id)
            assert final.released_at is not None and final.backend_pid is None
        with pytest.raises(DBAPIError):
            connection.execute(text("SELECT 1"))


def test_failed_containment_proofs_preserve_backend_identity_and_occupancy(responses, monkeypatch):
    from threading import Event

    from app.workers import response_control

    client, engine, _, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=2)
    monkeypatch.setattr(response_control, "ACTIVE_LIMIT_PER_WORKSPACE", 1)
    with Session(engine) as db:
        claimed = _claim(db, lease_seconds=60)
    guard = ResponseAttemptGuard(
        engine, claimed, stop=Event(), wall_deadline_monotonic=1e12
    )
    with engine.connect() as connection:
        guard.register_backend(connection)
        with Session(engine) as db:
            attempt = db.get(ResponseJobAttempt, claimed.attempt_id)
            identity = (attempt.backend_pid, attempt.backend_start, attempt.backend_application_name)
            db.expunge(attempt)
        for exited, backend_confirmed in ((False, True), (True, False)):
            with Session(engine) as db:
                assert finalize_attempt(
                    db, job_id=claimed.job_id, attempt_id=claimed.attempt_id, token=claimed.token,
                    code="lease_expired", exit_confirmed=exited,
                    backend_confirmed=backend_confirmed, actor_name="test",
                ) == "running"
                db.commit()
                held = db.get(ResponseJobAttempt, claimed.attempt_id)
                assert held.finished_at is not None and held.released_at is None
                assert (held.backend_pid, held.backend_start, held.backend_application_name) == identity
                assert _claim(db) is None
        with Session(engine) as db:
            assert stop_registered_backend(db, attempt, terminate=True)
            assert finalize_attempt(
                db, job_id=claimed.job_id, attempt_id=claimed.attempt_id, token=claimed.token,
                code="lease_expired", exit_confirmed=True, backend_confirmed=True, actor_name="test",
            ) == "queued"
            db.commit()
            released = db.get(ResponseJobAttempt, claimed.attempt_id)
            assert released.backend_pid is None and released.released_at is not None
            assert _claim(db) is not None
        with pytest.raises(DBAPIError):
            connection.execute(text("SELECT 1"))


def test_plan_activation_waits_at_the_control_row_before_touching_the_audit_chain(responses):
    from tests.postgres_session_barrier import PostgresSessionBarrier, SessionStep

    client, engine, _, catalogue = responses
    steps = [SessionStep("publisher", "hold"), SessionStep("operator", "blocked"),
             SessionStep("publisher", "commit"), SessionStep("operator", "activate")]
    with PostgresSessionBarrier(engine, session_names=["publisher", "operator"], steps=steps, timeout_seconds=0.2) as barrier:
        def hold(db):
            assert active_plan(db, lock=True) is None
            db.execute(text("INSERT INTO audit_logs (actor, action, target_type) VALUES ('barrier', 'update', 'run')"))

        barrier.step("publisher", "hold", hold)

        def blocked(db):
            with pytest.raises(DBAPIError) as caught:
                register_pilot_plan(db, plan=_plan(db, catalogue), operator="test-operator", activate=True)
            assert caught.value.orig.sqlstate in {"55P03", "57014"}
            db.rollback()
            assert db.query(PilotCatalogueRegistration).count() == 0

        barrier.step("operator", "blocked", blocked)
        barrier.step("publisher", "commit", lambda db: db.commit())

        def activate(db):
            registration, report = register_pilot_plan(db, plan=_plan(db, catalogue), operator="test-operator", activate=True)
            db.commit()
            assert report["ready"] and active_plan(db).registration.id == registration.id

        barrier.step("operator", "activate", activate)


@pytest.mark.parametrize("expire_before_final_fence", [False, True])
def test_real_retained_execution_publishes_job_pointer_and_history_atomically(
    responses, guarded_database, tmp_path, monkeypatch, expire_before_final_fence
):
    import hashlib
    import math
    from threading import Event

    from app.models.domain import (
        AnalysisResult,
        AnalysisRun,
        DataSource,
        ExperimentResponseResult,
        Measurement,
        RetainedStorageCapacity,
        ScientificStorageBudget,
        UploadedFile,
    )
    from app.workers.response_child import run_attempt
    from tests.scientific_read_fixtures import establish_scientific_read_fixture

    client, engine, actor, catalogue = responses
    created = client.post("/api/experiments", headers={"Idempotency-Key": str(uuid4())},
                          json={"name": "Retained study", "experiment_type": "optimization"})
    experiment_id = UUID(created.json()["result"]["id"])
    with Session(engine) as db:
        metric = db.get(MeasurementType, catalogue["metric_id"])
        run = Run(id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, experiment_id=experiment_id, name="Retained run",
                  origin_ts_utc=datetime(2026, 1, 1, tzinfo=timezone.utc), origin_kind="declared")
        db.add(run)
        db.flush()
        for index, (value, quality) in enumerate(((1.0, "good"), (3.0, "good"), (8.0, "bad"), (math.nan, "good"))):
            db.add(Measurement(id=uuid4(), workspace_id=run.workspace_id, run_id=run.id, measurement_type_id=metric.id,
                               measurement_type_version=metric.current_version, unit_id=catalogue["unit_id"],
                               time_hours=float(index), value_numeric=value, quality=quality))
        db.flush()
        establish_scientific_read_fixture(db, run_ids=[run.id])
        source = db.scalar(select(DataSource).where(DataSource.run_id == run.id))
        path = tmp_path / str(source.id) / "input.csv"
        path.parent.mkdir()
        path.write_bytes(b"synthetic fixture source: 1,3,8,NaN\n")
        uploaded = UploadedFile(id=uuid4(), workspace_id=run.workspace_id, filename="input.csv",
                                file_path=f"{source.id}/input.csv", file_size=path.stat().st_size)
        db.add(uploaded)
        db.flush()
        source.uploaded_file_id = uploaded.id
        source.checksum = hashlib.sha256(path.read_bytes()).hexdigest()
        digest = hashlib.sha256(b"Synthetic test quota, not production capacity approval").hexdigest()
        db.add(RetainedStorageCapacity(id=1, volume_device=tmp_path.stat().st_dev, minimum_free_bytes=0,
                                       reserved_bytes=0, measurement_digest=digest))
        db.add(ScientificStorageBudget(workspace_id=run.workspace_id, retained_limit_bytes=64 * 1024**2,
                                       accounted_bytes=0, reserved_bytes=0, measurement_digest=digest))
        db.commit()
        run_id = run.id
    with Session(engine) as db:
        registration, report = register_pilot_plan(
            db, plan=_plan(db, catalogue, source_unit_ids=[catalogue["unit_id"]]), operator="test-operator", activate=True)
        assert report["ready"], report["issues"]
        db.commit()
        registration_id = registration.id
    spec = {**_spec(catalogue, "sample_mean:v1")}
    assert _put_responses(client, experiment_id, {"responses": [{"label": "Mean", "position": 1, "is_primary": True, "spec": spec}]}).status_code == 200
    version = _versions(client, experiment_id)["Mean"]["active_spec"]
    admitted = _recompute(client, experiment_id, {"run_ids": [str(run_id)], "spec_version_ids": [version["id"]]})
    assert admitted.status_code == 202, admitted.text
    with Session(engine) as db:
        claimed = _claim(db, lease_seconds=120, wall_deadline_seconds=4 if expire_before_final_fence else 600,
                         sql_deadline_seconds=3 if expire_before_final_fence else 300)
    if expire_before_final_fence:
        from app.workers import response_control

        original_credential_check = response_control.assert_command_credential_current
        def cross_deadline(actor):
            sleep(max(0, (claimed.wall_deadline_at - datetime.now(timezone.utc)).total_seconds()) + 0.1)
            original_credential_check(actor)
        monkeypatch.setattr(response_control, "assert_command_credential_current", cross_deadline)
    outcome = run_attempt(claimed, database_url=guarded_database.database_url, storage_root=tmp_path,
                          max_retained_bytes=8 * 1024**2, stop=Event())
    if expire_before_final_fence:
        assert outcome == {"outcome": "failed", "code": "publication_fence_failed", "transient": False}
        with Session(engine) as db:
            job = db.get(ResponseJob, claimed.job_id)
            assert job.state == "running" and job.analysis_run_id is None
            assert db.query(AnalysisRun).filter_by(analysis_type="scientific_scalar").count() == 0
            assert db.query(ExperimentResponseResult).count() == 0
            assert db.get(ResponseJobAttempt, claimed.attempt_id).finished_at is None
        return
    assert outcome == {"outcome": "published", "pointer_advanced": True}
    with Session(engine) as db:
        job = db.get(ResponseJob, claimed.job_id)
        assert job.state == "succeeded" and job.analysis_run_id and job.analysis_result_id
        execution = db.get(AnalysisRun, job.analysis_run_id)
        result = db.get(AnalysisResult, job.analysis_result_id)
        assert execution.analysis_type == "scientific_scalar" and execution.input_manifest_id is not None
        assert result.scalar_outputs["value"] == 2
        pointer = db.query(ExperimentResponseResult).filter_by(job_id=job.id).one()
        assert (pointer.spec_version, pointer.analysis_run_id, pointer.input_manifest_id) == (1, execution.id, execution.input_manifest_id)
        assert pointer.plan_registration_id == registration_id and pointer.run_data_revision == 0
        attempt = db.get(ResponseJobAttempt, claimed.attempt_id)
        assert attempt.terminal_reason == PUBLISHED and attempt.finished_at is not None
        assert attempt.released_at is None and attempt.exit_confirmed_at is None
        audits = db.query(AuditLog).filter(AuditLog.target_id.in_([str(job.id), str(run_id)])).count()
        assert audits >= 2
        assert finalize_attempt(db, job_id=job.id, attempt_id=attempt.id, token=claimed.token, code=PUBLISHED,
                                exit_confirmed=True, backend_confirmed=True, actor_name="test") == "succeeded"
        db.commit()
        assert db.get(ResponseJobAttempt, claimed.attempt_id).released_at is not None
        execution_id = execution.id
    detail = client.get(f"/api/response-jobs/{claimed.job_id}").json()
    assert detail["state"] == "succeeded" and detail["result"]["analysis_run_id"] == str(execution_id)
    listed = client.get("/api/analysis-runs", params={"limit": 10})
    assert listed.status_code == 200, listed.text
    assert [row["id"] for row in listed.json()["analysis_runs"]] == [str(execution_id)]
    published = client.get(f"/api/analysis-runs/{execution_id}")
    assert published.status_code == 200, published.text
    assert published.json()["results"][0]["warnings"] == []
    again = run_attempt(claimed, database_url=guarded_database.database_url, storage_root=tmp_path,
                        max_retained_bytes=8 * 1024**2, stop=Event())
    assert again == {"outcome": "failed", "code": "cancelled", "transient": False}


def test_matrix_reports_complete_scope_empty_units_and_explicit_reference_state(responses, monkeypatch):
    from sqlalchemy import event
    from app.services import scientific_methods

    client, engine, _, catalogue = responses
    experiment_id, run_ids, reference_id = _experiment_with_runs(client, engine, runs=3)
    bound = client.post(
        f"/api/experiments/{experiment_id}/runs",
        json={"bindings": [
            {"run_id": str(run_id), "unit": {"position": index + 1, "sample_role": role,
                                             "block_label": block}}
            for index, (run_id, role, block) in enumerate(zip(
                run_ids, ("treatment", "control", "blank"), ("A", "A", None), strict=True
            ))
        ]},
        headers={"Idempotency-Key": str(uuid4()), "If-Match": _etag(client, experiment_id)},
    )
    assert bound.status_code == 200, bound.text
    planned = client.put(
        f"/api/experiments/{experiment_id}/design-units",
        json={"units": [{"position": 4, "sample_role": "treatment"}]},
        headers={"Idempotency-Key": str(uuid4()), "If-Match": _etag(client, experiment_id)},
    )
    assert planned.status_code == 200, planned.text
    with Session(engine) as db:
        db.get(Run, reference_id).status = "archived"
        db.commit()
    added = client.post(f"/api/experiments/{experiment_id}/reference-runs",
                        json={"run_id": str(reference_id), "label": "Archived control", "position": 1},
                        headers={"Idempotency-Key": str(uuid4()), "If-Match": _etag(client, experiment_id)})
    assert added.status_code == 200, added.text
    created = _put_responses(client, experiment_id, {"responses": [
        {"label": f"Response {index}", "position": index + 1, "is_primary": index == 0,
         "spec": _spec(catalogue)} for index in range(5)
    ]})
    assert created.status_code == 200, created.text
    captured = []

    def no_science(*_args, **_kwargs):
        pytest.fail("A prepared matrix must never evaluate science")

    def statements(_connection, _cursor, statement, *_args):
        lowered = statement.lower()
        assert not any(f"from {table}" in lowered or f"join {table}" in lowered
                       for table in ("measurements", "assay_results", "measurements_raw",
                                     "measurements_normalized", "scientific_manifest_chunks"))
        captured.append(lowered)

    monkeypatch.setattr(scientific_methods, "evaluate", no_science)
    event.listen(engine, "before_cursor_execute", statements)
    try:
        from app.db import database
        event.listen(database.engine, "before_cursor_execute", statements)
        try:
            first = client.get(f"/api/experiments/{experiment_id}/matrix", params={"limit": 1})
            second = client.get(f"/api/experiments/{experiment_id}/matrix", params={"limit": 2, "offset": 1})
        finally:
            event.remove(database.engine, "before_cursor_execute", statements)
    finally:
        event.remove(engine, "before_cursor_execute", statements)
    assert first.status_code == second.status_code == 200, first.text
    assert first.headers["Cache-Control"] == "private, no-store"
    one, two = first.json(), second.json()
    assert one["totals"] == two["totals"]
    assert one["totals"]["runs"] == 3 and one["totals"]["unexecuted_units"] == 1
    assert sum(group["count"] for group in one["totals"]["groups"]) == 3
    assert one["totals"]["active_responses"] == 5 and len(one["responses"]) == 4
    assert len(one["rows"]) == 1 and len(two["rows"]) == 2
    assert one["resolved_run_ids"] == two["resolved_run_ids"] == sorted(map(str, run_ids))
    assert all(cell["freshness"] == "uncomputed" and cell["scalar"] is None
               for row in [*one["rows"], *two["rows"]] for cell in row["cells"])
    assert captured
    params = [("reference_run_ids", str(reference_id)), ("run_ids", str(reference_id)),
              ("run_ids", str(run_ids[1]))]
    selected = client.get(f"/api/experiments/{experiment_id}/matrix", params=params)
    assert selected.status_code == 200, selected.text
    selected = selected.json()
    assert selected["totals"]["runs"] == 2 and selected["totals"]["references"] == 1
    assert selected["resolved_run_ids"] == [str(reference_id), str(run_ids[1])]
    assert selected["rows"][0]["archived"] and selected["rows"][0]["unit"] is None
    assert selected["rows"][0]["reference_label"] == "Archived control"
    assert selected["rows"][1]["unit"]["sample_role"] == "control"
    from app.services import prepared_study
    monkeypatch.setattr(prepared_study, "PREPARED_BYTES", 100)
    oversized = client.get(f"/api/experiments/{experiment_id}/matrix")
    assert oversized.status_code == 413
    assert oversized.json()["detail"]["code"] == "prepared_payload_too_large"


def test_matrix_bounds_visibility_and_legacy_pages_never_claim_complete_sorting(responses):
    from fastapi import HTTPException
    from app.db.database import scientific_read_session
    from app.schemas.prepared_study import PreparedSelection
    from app.services.prepared_study import prepare_study

    client, engine, _, catalogue = responses
    experiment_id, run_ids, foreign_id = _experiment_with_runs(client, engine, runs=501)
    created = _put_responses(client, experiment_id, {"responses": [
        {"label": "Titer", "position": 1, "is_primary": True, "spec": _spec(catalogue)}
    ]})
    assert created.status_code == 200, created.text
    path = f"/api/experiments/{experiment_id}/matrix"
    page = client.get(path, params={"offset": 499, "limit": 200})
    assert page.status_code == 200, page.text
    payload = page.json()
    assert payload["over_capacity"] and not payload["cohort_complete"]
    assert payload["totals"]["runs"] == 501 and len(payload["rows"]) == 2
    assert payload["resolved_run_ids"] == [row["id"] for row in payload["rows"]]
    column = payload["responses"][0]["id"]
    refused = client.get(path, params={"sort_response_id": column})
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "prepared_cohort_over_capacity"
    with scientific_read_session(engine) as db, pytest.raises(HTTPException) as failure:
        prepare_study(db, DEVELOPMENT_SANDBOX_ID, experiment_id, PreparedSelection())
    assert failure.value.detail["code"] == "prepared_cohort_over_capacity"
    for params in ({"limit": 201}, [("run_ids", str(run_ids[0]))] * 2,
                   [("response_ids", str(uuid4()))] * 13):
        assert client.get(path, params=params).status_code == 422
    for params in ({"run_ids": str(foreign_id)}, {"reference_run_ids": str(foreign_id)},
                   {"response_ids": str(uuid4())}):
        hidden = client.get(path, params=params)
        assert hidden.status_code == 404 and hidden.json()["detail"] == {"code": "not_found"}
        assert hidden.headers["Cache-Control"] == "private, no-store"


def test_matrix_snapshot_keeps_context_and_run_revisions_coherent_during_a_concurrent_edit(
    responses, monkeypatch,
):
    from app.models.domain import Experiment
    from app.services import prepared_study

    client, engine, _, _ = responses
    experiment_id, run_ids, _ = _experiment_with_runs(client, engine, runs=1)
    path = f"/api/experiments/{experiment_id}/matrix"
    before = client.get(path).json()
    original = prepared_study._cohort

    def concurrent_change(db, workspace_id, identity, selection):
        with Session(engine) as writer:
            writer.get(Run, run_ids[0]).data_revision += 1
            study = writer.get(Experiment, experiment_id)
            study.name = "Concurrent name"
            study.record_revision += 1
            study.context_revision += 1
            writer.commit()
        monkeypatch.setattr(prepared_study, "_cohort", original)
        return original(db, workspace_id, identity, selection)

    monkeypatch.setattr(prepared_study, "_cohort", concurrent_change)
    concurrent = client.get(path)
    assert concurrent.status_code == 200, concurrent.text
    assert concurrent.json() == before
    after = client.get(path).json()
    assert int(after["rows"][0]["data_revision"]) == int(before["rows"][0]["data_revision"]) + 1
    assert int(after["record_revision"]) == int(before["record_revision"]) + 1
    assert int(after["context_revision"]) == int(before["context_revision"]) + 1


def test_response_discovery_scopes_current_members_references_and_selected_ids(responses):
    from app.models.domain import Acquisition

    client, engine, _, _ = responses
    experiment_id, run_ids, reference_id = _experiment_with_runs(client, engine, runs=3)
    with Session(engine) as db:
        acquisitions = [Acquisition(id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, run_id=run_id,
                                    source_kind=kind, identity_status="recorded",
                                    native_origin={"schema_version": 1, "kind": "absolute_utc"})
                        for run_id, kind in [(run_ids[0], "timeseries"), (run_ids[1], "timeseries"),
                                             (reference_id, "timeseries"), (run_ids[0], "assay")]]
        db.add_all(acquisitions)
        db.commit()
        acquisition_ids = [row.id for row in acquisitions]
    base = f"/api/experiments/{experiment_id}/response-input-runs"
    first = client.get(base, params={"limit": 1})
    assert first.status_code == 200, first.text
    assert first.headers["Cache-Control"] == "private, no-store"
    assert first.json()["total"] == 3 and len(first.json()["runs"]) == 1
    selected = client.get(base, params=[("ids", str(run_ids[2])), ("ids", str(run_ids[0]))])
    assert selected.status_code == 200, selected.text
    assert selected.json()["total"] == 3
    assert selected.json()["selection_mode"] == "explicit" and selected.json()["limit"] == 2
    assert [row["id"] for row in selected.json()["runs"]] == list(map(str, (run_ids[2], run_ids[0])))
    added = client.post(f"/api/experiments/{experiment_id}/reference-runs",
                        json={"run_id": str(reference_id), "label": "Reference probe", "position": 1},
                        headers={"Idempotency-Key": str(uuid4()), "If-Match": _etag(client, experiment_id)})
    assert added.status_code == 200, added.text
    assert client.get(base).json()["total"] == 3
    combined = client.get(base, params={"include_references": True}).json()
    assert combined["total"] == 4
    reference = next(row for row in combined["runs"] if row["id"] == str(reference_id))
    assert reference["membership"] == "reference" and reference["reference_label"] == "Reference probe"
    assert reference["reference_id"] is not None
    reference_path = f"{base}/{reference_id}/acquisitions"
    assert client.get(reference_path).status_code == 404
    explicit_reference = client.get(reference_path, params={"as_reference": True})
    assert explicit_reference.status_code == 200, explicit_reference.text
    assert explicit_reference.json()["context"]["run"] == reference
    acquisition_path = f"{base}/{run_ids[0]}/acquisitions"
    assert client.get(acquisition_path).json()["total"] == 2
    assert client.get(acquisition_path, params={"source_kind": "timeseries"}).json()["total"] == 1
    for params in ({"ids": str(acquisition_ids[1])}, {"as_reference": True},
                   {"ids": str(acquisition_ids[3]), "source_kind": "timeseries"}):
        hidden = client.get(acquisition_path, params=params)
        assert hidden.status_code == 404 and hidden.json()["detail"] == {"code": "not_found"}
        assert hidden.headers["Cache-Control"] == "private, no-store"
    with Session(engine) as db:
        db.get(Run, reference_id).status = "archived"
        db.commit()
    assert client.get(base, params={"include_references": True}).json()["total"] == 3
    assert client.get(base, params={"include_references": True, "include_archived": True}).json()["total"] == 4
    assert client.get(reference_path, params={"as_reference": True}).json()["context"]["run"]["status"] == "archived"
    removed = client.post(f"/api/experiments/{experiment_id}/reference-runs/{reference_id}/remove",
                          headers={"Idempotency-Key": str(uuid4()), "If-Match": _etag(client, experiment_id)})
    assert removed.status_code == 200, removed.text
    assert client.get(reference_path, params={"as_reference": True}).status_code == 404


def test_response_discovery_metadata_pages_omit_large_blobs_and_refuse_bytes_before_hydration(
    responses, monkeypatch,
):
    from sqlalchemy import event
    from app.api.endpoints import runs
    from app.db import database
    from app.models.domain import Acquisition, ProcessPhase, RunEvent
    from app.services import scientific_methods

    client, engine, _, _ = responses
    experiment_id, run_ids, _ = _experiment_with_runs(client, engine, runs=1)
    run_id = run_ids[0]
    with Session(engine) as db:
        acquisitions = [Acquisition(
            id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, run_id=run_id,
            source_kind="timeseries", identity_status="recorded",
            native_origin={"schema_version": 1, "kind": "absolute_utc",
                           "unused": "x" * 300000 if index == 0 else "small"},
            instrument_label="🧪" * 255, channel_label="🧪" * 255,
            technical_replicate_label="🧪" * 255,
        ) for index in range(100)]
        events = [RunEvent(id=uuid4(), run_id=run_id, event_type="feed", event_ts_utc=None,
                           time_source="manual", description="x" * 300000 if index == 0 else None)
                  for index in range(53)]
        phases = [ProcessPhase(id=uuid4(), run_id=run_id, phase_type="feed",
                               start_time_hours=float(index),
                               description="x" * 300000 if index == 0 else None)
                  for index in range(53)]
        db.add_all([*acquisitions, *events, *phases])
        db.commit()
        acquisition_ids = sorted(row.id for row in acquisitions)
        event_ids = sorted(row.id for row in events)
        phase_ids = sorted(row.id for row in phases)
    queries = []

    def no_science(*_args, **_kwargs):
        pytest.fail("Discovery must not compute science or run durations")

    def record(_conn, _cursor, statement, *_args):
        lowered = statement.lower()
        assert not any(f"from {table}" in lowered or f"join {table}" in lowered
                       for table in ("measurements", "measurements_raw", "measurements_normalized",
                                     "assay_results", "analysis_results", "scientific_input_manifests"))
        queries.append(lowered)

    monkeypatch.setattr(scientific_methods, "evaluate", no_science)
    monkeypatch.setattr(runs, "_measured_durations", no_science)
    base = f"/api/experiments/{experiment_id}/response-input-runs/{run_id}"
    event.listen(database.engine, "before_cursor_execute", record)
    try:
        for family, key, expected_ids in (("events", "events", event_ids), ("phases", "phases", phase_ids)):
            first = client.get(f"{base}/{family}")
            assert first.status_code == 200, first.text
            assert first.json()["total"] == 53 and len(first.json()[key]) == 50
            second = client.get(f"{base}/{family}", params={"offset": 50}).json()
            assert len(second[key]) == 3 and second["total"] == 53
            selected = client.get(f"{base}/{family}", params=[("ids", str(expected_ids[-1])),
                                                             ("ids", str(expected_ids[0]))]).json()
            assert [row["id"] for row in selected[key]] == list(map(str, (expected_ids[-1], expected_ids[0])))
            assert all("description" not in row and "metadata" not in row for row in first.json()[key])
        acquisitions = client.get(f"{base}/acquisitions")
        assert acquisitions.status_code == 200, acquisitions.text
        assert acquisitions.json()["total"] == 100 and len(acquisitions.json()["acquisitions"]) == 50
        assert acquisitions.json()["acquisitions"][0]["native_origin"] == {"schema_version": 1, "kind": "absolute_utc"}
        assert "eligible" not in acquisitions.json()["acquisitions"][0]
        queries.clear()
        excessive = client.get(f"{base}/acquisitions", params={"limit": 200})
        assert excessive.status_code == 413, excessive.text
        assert excessive.json()["detail"]["code"] == "response_input_metadata_too_large"
        assert not any(query.startswith("select acquisitions.id,") for query in queries)
        resolved = client.get(f"{base}/acquisitions", params={"ids": str(acquisition_ids[-1])})
        assert resolved.status_code == 200, resolved.text
        assert resolved.json()["acquisitions"][0]["id"] == str(acquisition_ids[-1])
        for params in ({"limit": 201}, {"offset": 1, "ids": str(acquisition_ids[0])},
                       [("ids", str(acquisition_ids[0]))] * 2):
            invalid = client.get(f"{base}/acquisitions", params=params)
            assert invalid.status_code == 422
            assert invalid.headers["Cache-Control"] == "private, no-store"
    finally:
        event.remove(database.engine, "before_cursor_execute", record)


def test_selected_metric_uuid_discovery_keeps_inactive_unreviewed_labels_and_old_code_route(responses):
    client, engine, _, catalogue = responses
    with Session(engine) as db:
        current = db.get(MeasurementType, catalogue["metric_id"])
        current.is_active = False
        current.is_reviewed = False
        selected = MeasurementType(id=uuid4(), code="selected", name="Selected is still a valid code",
                                   data_type="numeric", is_active=True, is_reviewed=True)
        db.add(selected)
        db.commit()
        selected_id = selected.id
    response = client.get("/api/metric-types/selected", params=[("ids", str(selected_id)),
                                                              ("ids", str(catalogue["metric_id"]))])
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "private, no-store"
    payload = response.json()
    assert [row["id"] for row in payload["metrics"]] == list(map(str, (selected_id, catalogue["metric_id"])))
    assert not payload["metrics"][1]["is_active"] and not payload["metrics"][1]["is_reviewed"]
    assert isinstance(payload["catalogue_epoch"], str)
    assert client.get("/api/metrics/selected").json()["id"] == str(selected_id)
    assert client.get("/api/metric-types/selected", params={"ids": str(uuid4())}).status_code == 404
    for params in ([("ids", str(selected_id))] * 2, [("ids", str(selected_id))] * 13):
        assert client.get("/api/metric-types/selected", params=params).status_code == 422


def test_summary_reports_uncomputed_denominators_and_requires_explicit_visible_factor_source(responses):
    client, engine, _, catalogue = responses
    experiment_id, run_ids, _ = _experiment_with_runs(client, engine, runs=2)
    bound = client.post(
        f"/api/experiments/{experiment_id}/runs",
        json={"bindings": [{"run_id": str(run_ids[0]),
                            "unit": {"position": 1, "sample_role": "control", "block_label": "A"}}]},
        headers={"Idempotency-Key": str(uuid4()), "If-Match": _etag(client, experiment_id)},
    )
    assert bound.status_code == 200, bound.text
    defined = _put_responses(client, experiment_id, {"responses": [{
        "label": "Titer", "position": 1, "is_primary": True, "spec": _spec(catalogue),
    }]})
    assert defined.status_code == 200, defined.text
    response = client.get(f"/api/experiments/{experiment_id}/summary", params={"limit": 1})
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "private, no-store"
    summary = response.json()["responses"][0]
    assert summary["candidate_count"] == 2 and summary["eligible_count"] == 0
    assert summary["exclusions"] == {"uncomputed": 1, "unplanned": 1}
    assert summary["members"] == []
    assert {block["block_label"] for block in summary["blocks"]} == {"A", None}
    missing_source = client.get(f"/api/experiments/{experiment_id}/summary", params={"factor_id": str(uuid4())})
    assert missing_source.status_code == 422
    hidden = client.get(f"/api/experiments/{experiment_id}/summary", params={
        "factor_id": str(uuid4()), "condition_kind": "recorded",
    })
    assert hidden.status_code == 404 and hidden.json()["detail"] == {"code": "not_found"}


def test_prepared_completion_freezes_all_columns_and_home_reference_coverage(responses, monkeypatch):
    from app.models.domain import ExperimentCompletionSnapshot, ExperimentCompletionScalarPin
    from app.services import completion_responses
    from tests.test_study_planning_commands import _transition

    client, engine, _, catalogue = responses
    experiment_id, run_ids, reference_id = _experiment_with_runs(client, engine, runs=3)
    assert _transition(client, experiment_id, {"action": "start"}).status_code == 200
    body = {"action": "complete", "conclusion": "Reviewed all executions."}
    empty = _transition(client, experiment_id, body)
    assert empty.status_code == 409 and empty.json()["detail"]["reasons"] == ["no_response_definitions"]
    defined = _put_responses(client, experiment_id, {"responses": [
        {"label": f"Response {index}", "position": index + 1, "is_primary": index == 0,
         "spec": _spec(catalogue)} for index in range(5)
    ]})
    assert defined.status_code == 200, defined.text
    added = client.post(f"/api/experiments/{experiment_id}/reference-runs",
                        json={"run_id": str(reference_id), "label": "Prior batch", "position": 1},
                        headers={"Idempotency-Key": str(uuid4()), "If-Match": _etag(client, experiment_id)})
    assert added.status_code == 200, added.text
    with Session(engine) as db:
        db.get(Run, run_ids[-1]).status = "archived"
        db.commit()
    incomplete = _transition(client, experiment_id, body)
    assert incomplete.status_code == 409 and incomplete.json()["detail"]["reasons"] == ["uncomputed_response"]
    for request in ({**body, "acknowledge_incomplete": True}, {**body, "reason": "Pending"}):
        assert _transition(client, experiment_id, request).status_code == 409
    original = completion_responses.prepare_study
    locked = []

    def check_concurrent_locks(db, *args, **kwargs):
        with engine.connect() as other:
            for statement, values in (
                ("SELECT id FROM experiments WHERE id=:id FOR UPDATE NOWAIT", {"id": experiment_id}),
                ("SELECT id FROM runs WHERE id=:id FOR UPDATE NOWAIT", {"id": reference_id}),
                ("SELECT id FROM experiment_response_definitions WHERE experiment_id=:id FOR UPDATE NOWAIT", {"id": experiment_id}),
                ("SELECT id FROM active_pilot_catalogue_plan WHERE id=1 FOR UPDATE NOWAIT", {}),
            ):
                with pytest.raises(DBAPIError) as caught:
                    other.execute(text(statement), values)
                assert caught.value.orig.sqlstate == "55P03"
                other.rollback()
                locked.append(statement)
        return original(db, *args, **kwargs)

    monkeypatch.setattr(completion_responses, "prepare_study", check_concurrent_locks)
    completed = _transition(client, experiment_id, {**body, "acknowledge_incomplete": True,
                                                   "reason": "Documented missing preparation."})
    assert completed.status_code == 200, completed.text
    assert len(locked) == 4
    listed = client.get(f"/api/experiments/{experiment_id}/completion-snapshots").json()
    assert listed["total"] == 1 and "response_manifest" not in listed["snapshots"][0]
    snapshot_id = listed["snapshots"][0]["id"]
    detail = client.get(f"/api/experiments/{experiment_id}/completion-snapshots/{snapshot_id}").json()
    manifest = detail["response_manifest"]
    assert manifest["incomplete_reasons"] == ["uncomputed_response"]
    assert len(manifest["matrix"]["responses"]) == 5
    assert len(manifest["matrix"]["rows"]) == 4
    assert {row["id"] for row in manifest["matrix"]["rows"]} == set(map(str, [*run_ids, reference_id]))
    assert detail["scalar_pins"]["total"] == 0
    with Session(engine) as db:
        assert db.query(ExperimentCompletionSnapshot).count() == 1
        assert db.query(ExperimentCompletionScalarPin).count() == 0
        assert db.query(ResponseJob).count() == 0


@pytest.mark.integration
def test_a_storage_refusal_names_its_cause_and_figures_on_the_job(responses):
    """`storage_refused` alone told an operator nothing about what to free or raise."""
    from app.workers.response_control import finalize_attempt

    client, engine, actor, catalogue = responses
    experiment_id = _queued_jobs(client, engine, catalogue, runs=1)
    with Session(engine) as db:
        claimed = _claim(db)
        finalize_attempt(
            db,
            job_id=claimed.job_id,
            attempt_id=claimed.attempt_id,
            token=claimed.token,
            code="storage_refused",
            detail={
                "refusal": "retained_capacity_exhausted",
                "requested_bytes": 2147483648,
                "available_bytes": 16384,
            },
            exit_confirmed=True,
            backend_confirmed=True,
            actor_name="tester",
        )
        db.commit()
    read = client.get(f"/api/response-jobs/{claimed.job_id}")
    assert read.status_code == 200, read.text
    body = read.json()
    assert body["state"] == "failed" and body["failure_code"] == "storage_refused"
    assert body["failure_detail"] == {
        "refusal": "retained_capacity_exhausted",
        "requested_bytes": 2147483648,
        "available_bytes": 16384,
    }


@pytest.mark.integration
def test_an_exhausted_scientific_reservation_reports_both_byte_figures(responses, tmp_path):
    from app.models.domain import RetainedStorageCapacity, ScientificStorageBudget
    from app.services.retained_storage import RetainedStorageError, reserve_scientific_storage

    client, engine, actor, catalogue = responses
    _experiment_with_runs(client, engine, runs=1)
    with Session(engine) as db:
        digest = "0" * 64
        db.add(
            RetainedStorageCapacity(
                id=1,
                volume_device=tmp_path.stat().st_dev,
                minimum_free_bytes=0,
                reserved_bytes=0,
                measurement_digest=digest,
            )
        )
        db.add(
            ScientificStorageBudget(
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                retained_limit_bytes=1024,
                accounted_bytes=0,
                reserved_bytes=0,
                measurement_digest=digest,
            )
        )
        db.commit()
    with pytest.raises(RetainedStorageError) as refused:
        reserve_scientific_storage(
            engine,
            actor,
            request_id=uuid4(),
            attempt_id=uuid4(),
            max_bytes=64 * 1024**2,
            storage_root=tmp_path,
        )
    assert refused.value.code == "retained_capacity_exhausted"
    assert refused.value.detail == {"requested_bytes": 64 * 1024**2, "available_bytes": 1024}
