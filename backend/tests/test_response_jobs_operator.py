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

from app.models.domain import (
    ActivePilotCataloguePlan,
    AuditLog,
    PilotCatalogueRegistration,
    Unit,
    UnitAlias,
)
from app.services.pilot_catalogue_plans import (
    PlanRegistrationError,
    active_plan,
    register_pilot_plan,
)
from tests.migration_fixtures import _alembic, prepared_target
from tests.response_fixtures import (
    _activate_plan,
    _experiment_with_runs,
    _plan,
    _put_responses,
    _recompute,
    _spec,
    _titer_selection,
    _versions,
)
from tests.response_fixtures import (
    responses as responses,
)

pytestmark = pytest.mark.integration


BACKEND_ROOT = Path(__file__).resolve().parents[1]


def test_changed_conversion_stales_the_registered_plan_until_a_fresh_registration_is_activated(
    responses,
):
    client, engine, _, catalogue = responses
    experiment_id, selection, _ = _titer_selection(client, engine, catalogue, runs=1)
    source_id = uuid4()
    with Session(engine) as db, db.begin():
        db.add(
            Unit(
                id=source_id,
                symbol="synthetic-source",
                name="Synthetic source",
                unit_type="test",
                base_unit_id=catalogue["unit_id"],
                conversion_factor_numerator=2,
                conversion_factor_denominator=1,
            )
        )
    first_registration = _activate_plan(engine, catalogue, source_unit_ids=[source_id])
    with Session(engine) as db:
        assert active_plan(db).registration.id == first_registration
        repeated, _ = register_pilot_plan(
            db,
            plan=_plan(db, catalogue, source_unit_ids=[source_id]),
            operator="test-operator",
            activate=True,
        )
        assert repeated.id == first_registration
        assert db.query(PilotCatalogueRegistration).count() == 1
        with pytest.raises(PlanRegistrationError) as caught:
            register_pilot_plan(
                db,
                plan=_plan(db, catalogue, source_unit_ids=[uuid4()]),
                operator="test-operator",
                activate=False,
            )
        assert {issue["code"] for issue in caught.value.report["issues"]} == {"unit_missing"}
        db.rollback()
        db.get_one(Unit, source_id).conversion_factor_numerator = 3
        db.commit()
    stale = _recompute(client, experiment_id, selection)
    assert stale.status_code == 409
    assert stale.json()["detail"] == {
        "code": "pilot_plan_stale",
        "changed_rows": [{"table": "units", "key": str(source_id)}],
    }
    fresh = _activate_plan(engine, catalogue, source_unit_ids=[source_id])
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


def test_new_alias_that_collides_with_an_approved_symbol_stales_the_plan(responses):
    client, engine, _, catalogue = responses
    experiment_id, selection, _ = _titer_selection(client, engine, catalogue, runs=1)
    with Session(engine) as db, db.begin():
        unrelated = Unit(symbol="other-unit", name="Other unit", unit_type="test")
        db.add(unrelated)
        db.flush()
        other_id = unrelated.id
        approved_symbol = db.get_one(Unit, catalogue["unit_id"]).symbol
    _activate_plan(engine, catalogue)
    alias_id = uuid4()
    with Session(engine) as db, db.begin():
        db.add(UnitAlias(id=alias_id, unit_id=other_id, alias=approved_symbol))
    stale = _recompute(client, experiment_id, selection)
    assert stale.status_code == 409
    assert stale.json()["detail"] == {
        "code": "pilot_plan_stale",
        "changed_rows": [
            {"table": "units", "key": str(other_id)},
            {"table": "unit_aliases", "key": str(alias_id)},
        ],
    }


def test_operator_command_registers_and_activates_only_a_valid_plan(
    responses, guarded_database, tmp_path
):
    client, engine, _, catalogue = responses
    with Session(engine) as db:
        plan = _plan(db, catalogue)
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(plan.model_dump_json())

    def command(*arguments):
        return subprocess.run(
            [sys.executable, "-m", "app.db.pilot_catalogue", *arguments],
            cwd=BACKEND_ROOT,
            env=guarded_database.child_environment(),
            capture_output=True,
            text=True,
            check=False,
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


def test_operator_command_refuses_a_dimensionless_approval_and_names_its_value(
    responses, guarded_database, tmp_path
):
    _, engine, _, catalogue = responses
    with Session(engine) as db:
        payload = _plan(db, catalogue).model_dump(mode="json")
    approval = payload["metrics"][0]
    del approval["absent_unit"]
    approval.update(canonical_unit_id=None, dimensionless=True)
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(payload))
    refused = subprocess.run(
        [
            sys.executable,
            "-m",
            "app.db.pilot_catalogue",
            "--plan",
            str(plan_path),
            "--activate",
            "--actor",
            "Operator test",
        ],
        cwd=BACKEND_ROOT,
        env=guarded_database.child_environment(),
        capture_output=True,
        text=True,
        check=False,
    )
    assert refused.returncode == 1, refused.stderr
    report = json.loads(refused.stdout)
    assert (report["registered"], report["activated"]) == (False, False)
    [issue] = [
        issue for issue in report["issues"] if issue["code"] == "dimensionless_approval_removed"
    ]
    assert issue["reference"] == "metrics.0"
    assert f"Approval {catalogue['metric_id']} carries dimensionless=True" in issue["detail"]
    with Session(engine) as db:
        assert db.query(PilotCatalogueRegistration).count() == 0


def test_an_active_registration_stored_under_the_earlier_plan_schema_reads_as_inactive(
    responses, monkeypatch
):
    from app.services import pilot_catalogue_plans
    from app.services.scientific_catalog import unit_evidence_fingerprints

    client, engine, _, catalogue = responses
    experiment_id, run_ids, _ = _experiment_with_runs(client, engine)
    legacy = {
        "schema_version": 1,
        "expected_catalogue_digest": "0" * 64,
        "reviewer": "Earlier reviewer",
        "reviewed_at": "2026-10-01T00:00:00+00:00",
        "metrics": [
            {
                "metric_id": str(catalogue["metric_id"]),
                "canonical_unit_id": None,
                "dimensionless": True,
                "source_unit_ids": [],
                "rationale": "Earlier unitless",
                "conversions": [],
            }
        ],
    }
    with monkeypatch.context() as patched:
        patched.setattr(pilot_catalogue_plans, "canonical_plan", lambda plan: (legacy, "e" * 64))
        legacy_id = _activate_plan(engine, catalogue, absent_unit="adopt_canonical")
    with Session(engine) as db:
        assert db.get(ActivePilotCataloguePlan, 1).registration_id == legacy_id
        assert db.get(PilotCatalogueRegistration, legacy_id).plan == legacy
        assert active_plan(db) is None
        assert unit_evidence_fingerprints(db).adopt_canonical == {}
    _put_responses(
        client,
        experiment_id,
        {
            "responses": [
                {"label": "Titer", "position": 1, "is_primary": True, "spec": _spec(catalogue)}
            ]
        },
    )
    version_id = _versions(client, experiment_id)["Titer"]["active_spec"]["id"]
    selection = {"run_ids": [str(run_ids[0])], "spec_version_ids": [version_id]}
    inactive = _recompute(client, experiment_id, selection)
    assert (
        inactive.status_code == 409 and inactive.json()["detail"]["code"] == "pilot_plan_inactive"
    )
    current = _activate_plan(engine, catalogue, absent_unit="adopt_canonical")
    with Session(engine) as db:
        assert active_plan(db).registration.id == current
        assert unit_evidence_fingerprints(db).adopt_canonical == {
            str(catalogue["metric_id"]): str(catalogue["unit_id"])
        }
    assert _recompute(client, experiment_id, selection).status_code == 202


def test_populated_upgrade_installs_only_the_empty_control_row_and_keeps_history(guarded_database):
    target = prepared_target(guarded_database, "responses", "retained_inputs_20260905_01")
    engine = create_engine(target.migration_database_url)
    ids = {name: uuid4() for name in ("workspace", "experiment", "run", "analysis")}
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO workspaces (id,slug,name) VALUES (:workspace,'responses','Upgrade')"
                ),
                ids,
            )
            connection.execute(
                text(
                    "INSERT INTO experiments (id,workspace_id,name,status,experiment_type) VALUES (:experiment,:workspace,'Historic','active','unknown')"
                ),
                ids,
            )
            connection.execute(
                text(
                    "INSERT INTO runs (id,workspace_id,experiment_id,name) VALUES (:run,:workspace,:experiment,'Run')"
                ),
                ids,
            )
            connection.execute(
                text(
                    "INSERT INTO analysis_runs (id,workspace_id,run_id,analysis_type,method_version) VALUES (:analysis,:workspace,:run,'growth_rate','legacy:v1')"
                ),
                ids,
            )
        upgrade = _alembic(target, "upgrade", "artifact_job_kind_20261116_01")
        assert upgrade.returncode == 0, upgrade.stderr
        with engine.connect() as connection:
            assert connection.execute(text("SELECT count(*) FROM analysis_runs")).scalar_one() == 1
        upgrade = _alembic(target, "upgrade", "head")
        assert upgrade.returncode == 0, upgrade.stderr
        check = _alembic(target, "check")
        assert check.returncode == 0, check.stdout + check.stderr
        with engine.connect() as connection:
            assert connection.execute(
                text("SELECT registration_id, control_revision FROM active_pilot_catalogue_plan")
            ).all() == [(None, 0)]
            assert (
                connection.execute(
                    text("SELECT count(*) FROM pilot_catalogue_registrations")
                ).scalar_one()
                == 0
            )
            assert connection.execute(
                text("SELECT status, experiment_type FROM experiments")
            ).all() == [("active", "unknown")]
            assert connection.execute(text("SELECT count(*) FROM response_jobs")).scalar_one() == 0
            target_types = connection.execute(
                text(
                    "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'audit_logs_target_type_check' AND conrelid = 'public.audit_logs'::regclass"
                )
            ).scalar_one()
            assert "'response_job'" in target_types and "'pilot_catalogue_plan'" in target_types
    finally:
        engine.dispose()


def test_plan_activation_waits_at_the_control_row(responses):
    from tests.postgres_session_barrier import PostgresSessionBarrier, SessionStep

    client, engine, _, catalogue = responses
    steps = [
        SessionStep("publisher", "hold"),
        SessionStep("operator", "blocked"),
        SessionStep("publisher", "commit"),
        SessionStep("operator", "activate"),
    ]
    with PostgresSessionBarrier(
        engine, session_names=["publisher", "operator"], steps=steps, timeout_seconds=0.2
    ) as barrier:

        def hold(db):
            assert active_plan(db, lock=True) is None

        barrier.step("publisher", "hold", hold)

        def blocked(db):
            with pytest.raises(DBAPIError) as caught:
                register_pilot_plan(
                    db, plan=_plan(db, catalogue), operator="test-operator", activate=True
                )
            assert caught.value.orig.sqlstate == "55P03"
            db.rollback()
            assert db.query(PilotCatalogueRegistration).count() == 0

        barrier.step("operator", "blocked", blocked)
        barrier.step("publisher", "commit", lambda db: db.commit())

        def activate(db):
            registration, report = register_pilot_plan(
                db, plan=_plan(db, catalogue), operator="test-operator", activate=True
            )
            db.commit()
            assert report["ready"] and active_plan(db).registration.id == registration.id

        barrier.step("operator", "activate", activate)
