"""Response catalogue registration, activation and populated upgrades."""

import json
import subprocess
import sys
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.db.test_database import reset_test_database
from app.models.domain import ActivePilotCataloguePlan, AuditLog, PilotCatalogueRegistration
from app.services.pilot_catalogue_plans import (
    PlanRegistrationError,
    active_plan,
    register_pilot_plan,
)

from tests.response_fixtures import (
    _activate_plan,
    _experiment_with_runs,
    _plan,
    _put_responses,
    _recompute,
    _spec,
    _versions,
    responses as responses,
)

pytestmark = pytest.mark.integration


BACKEND_ROOT = Path(__file__).resolve().parents[1]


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
