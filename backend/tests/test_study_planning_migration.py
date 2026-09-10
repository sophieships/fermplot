"""Populated planning upgrade and database-enforced retained design lineage."""

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.db.test_database import reset_test_database
from app.models.domain import (
    ConditionAssignment,
    Experiment,
    ExperimentChange,
    ExperimentDesignUnit,
    FactorDefinition,
    FactorDefinitionVersion,
    Run,
    Workspace,
)
from tests.postgres_session_barrier import PostgresSessionBarrier, SessionStep

pytestmark = pytest.mark.integration
BACKEND_ROOT = Path(__file__).resolve().parents[1]


def _alembic(target, *arguments):
    return subprocess.run(
        [sys.executable, "-m", "alembic", *arguments],
        cwd=BACKEND_ROOT,
        env=target.child_environment(),
        capture_output=True,
        text=True,
        check=False,
    )


def test_populated_planning_upgrade_preserves_identity_and_unknown_science(guarded_database):
    target = guarded_database.for_sibling_database(f"{guarded_database.target.database}_planning")
    reset_test_database(target)
    engine = create_engine(target.migration_database_url)
    workspace_id = uuid4()
    experiment_ids = [uuid4() for _ in range(3)]
    runs = sorted([uuid4(), uuid4()])
    timestamp = datetime(2025, 1, 2, tzinfo=timezone.utc)
    try:
        previous = _alembic(target, "upgrade", "sample_imports_20260905_01")
        assert previous.returncode == 0, previous.stderr
        with engine.begin() as connection:
            connection.execute(
                text("INSERT INTO workspaces (id,slug,name) VALUES (:id,'planning','Planning')"),
                {"id": workspace_id},
            )
            for experiment_id, status in zip(
                experiment_ids, ("active", "prototype", "legacy"), strict=True
            ):
                connection.execute(
                    text("""
                    INSERT INTO experiments (id,workspace_id,name,objective,status,metadata,created_at,updated_at)
                    VALUES (:id,:workspace,'Legacy study','Original objective',:status,CAST(:metadata AS jsonb),:time,:time)
                    """),
                    {
                        "id": experiment_id,
                        "workspace": workspace_id,
                        "status": status,
                        "metadata": json.dumps({"original": True}),
                        "time": timestamp,
                    },
                )
            for run_id, status in zip(runs, ("completed", "archived"), strict=True):
                connection.execute(
                    text("""
                    INSERT INTO runs (id, workspace_id, experiment_id, name, status, created_at)
                    VALUES (:id,:workspace,:experiment,'Home run',:status,:time)
                    """),
                    {
                        "id": run_id,
                        "workspace": workspace_id,
                        "experiment": experiment_ids[0],
                        "status": status,
                        "time": timestamp,
                    },
                )
        upgraded = _alembic(target, "upgrade", "study_planning_20260905_01")
        assert upgraded.returncode == 0, upgraded.stderr
        with engine.connect() as connection:
            rows = (
                connection.execute(text("SELECT * FROM experiments ORDER BY id")).mappings().all()
            )
            by_id = {row["id"]: row for row in rows}
            for experiment_id, status in zip(
                experiment_ids, ("active", "prototype", "legacy"), strict=True
            ):
                row = by_id[experiment_id]
                assert row["status"] == ("active" if status == "active" else "legacy")
                assert row["legacy_status"] == (None if status == "active" else status)
                assert row["objective"] == "Original objective"
                assert row["metadata"] == {"original": True}
                assert row["created_at"] == row["updated_at"] == timestamp
                assert row["experiment_type"] == "unknown"
                assert row["owner_membership_id"] is row["program"] is None
                assert row["record_revision"] == row["context_revision"] == 0
            units = (
                connection.execute(text("SELECT * FROM experiment_design_units ORDER BY position"))
                .mappings()
                .all()
            )
            assert [row["current_run_id"] for row in units] == runs
            assert [row["position"] for row in units] == [1, 2]
            assert all(
                row["sample_role"] == "unclassified" and row["label"] is None for row in units
            )
            bindings = (
                connection.execute(text("SELECT * FROM experiment_unit_bindings")).mappings().all()
            )
            assert len(bindings) == 2
            assert all(row["bound_at"] is row["bound_change_id"] is None for row in bindings)
            assert (
                connection.execute(text("SELECT count(*) FROM condition_assignments")).scalar_one()
                == 0
            )
        retained_receipt = uuid4()
        with engine.begin() as connection:
            connection.execute(text("""
                INSERT INTO command_receipts
                (id,workspace_id,principal_id,principal_type,operation,idempotency_key,request_hash,
                 status_code,result_kind,result_id,result_record_revision,result_context_revision,experiment_id)
                VALUES (:id,:workspace,:principal,'user','experiment.update','retained-receipt',:hash,
                 200,'experiment',:experiment,0,0,:experiment)
            """), {"id": retained_receipt, "workspace": workspace_id, "principal": uuid4(), "hash": "0" * 64, "experiment": experiment_ids[0]})
        head = _alembic(target, "upgrade", "head")
        assert head.returncode == 0, head.stderr
        with engine.connect() as connection:
            retained = connection.execute(
                text(
                    "SELECT run_id, bound_at, bound_change_id FROM experiment_unit_bindings ORDER BY run_id"
                )
            ).all()
            assert [row.run_id for row in retained] == runs
            assert all(row.bound_at is row.bound_change_id is None for row in retained)
            milestones = connection.execute(text("SELECT started_at,completed_at,archived_at,archived_from_status FROM experiments")).all()
            assert all(all(value is None for value in row) for row in milestones)
            association = connection.execute(text("SELECT experiment_id,record_revision,context_revision FROM command_receipt_experiments WHERE receipt_id=:id"), {"id": retained_receipt}).one()
            assert tuple(association) == (experiment_ids[0], 0, 0)
        checked = _alembic(target, "check")
        assert checked.returncode == 0, checked.stdout + checked.stderr
    finally:
        engine.dispose()


@pytest.fixture
def design(guarded_database):
    engine = create_engine(guarded_database.database_url)
    workspace, foreign_workspace = uuid4(), uuid4()
    experiment, other_experiment = uuid4(), uuid4()
    run, unit, factor, version, change = [uuid4() for _ in range(5)]
    with Session(engine) as db:
        db.add_all(
            [
                Workspace(id=workspace, slug=str(workspace), name="Workspace"),
                Workspace(id=foreign_workspace, slug=str(foreign_workspace), name="Foreign"),
            ]
        )
        db.flush()
        db.add_all(
            [
                Experiment(id=experiment, workspace_id=workspace, name="Study"),
                Experiment(id=other_experiment, workspace_id=workspace, name="Other study"),
            ]
        )
        db.flush()
        db.add_all(
            [
                Run(id=run, workspace_id=workspace, experiment_id=experiment, name="Run"),
                ExperimentDesignUnit(
                    id=unit, workspace_id=workspace, experiment_id=experiment, position=1
                ),
                FactorDefinition(
                    id=factor,
                    workspace_id=workspace,
                    experiment_id=experiment,
                    name="pH",
                    kind="numeric",
                    position=1,
                ),
                ExperimentChange(
                    id=change,
                    workspace_id=workspace,
                    experiment_id=experiment,
                    operation="experiment.create",
                    actor_name="Test",
                    record_revision=1,
                    context_revision=1,
                    digest="0" * 64,
                    after_snapshot={},
                ),
            ]
        )
        db.flush()
        db.add(
            FactorDefinitionVersion(
                id=version,
                workspace_id=workspace,
                experiment_id=experiment,
                factor_id=factor,
                version=1,
                name="pH",
                kind="numeric",
                dimensionless=True,
            )
        )
        db.commit()
    try:
        yield (
            engine,
            dict(
                workspace=workspace,
                foreign_workspace=foreign_workspace,
                experiment=experiment,
                other_experiment=other_experiment,
                run=run,
                unit=unit,
                factor=factor,
                version=version,
                change=change,
            ),
        )
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "mutation",
    [
        "UPDATE experiment_design_units SET workspace_id = :foreign_workspace WHERE id = :unit",
        "UPDATE experiment_design_units SET experiment_id = :other_experiment WHERE id = :unit",
        "UPDATE factor_definitions SET kind = 'categorical' WHERE id = :factor",
        "UPDATE factor_definition_versions SET name = 'rewritten' WHERE id = :version",
        "UPDATE experiment_changes SET after_snapshot = '{}'::jsonb WHERE id = :change",
        "DELETE FROM experiment_changes WHERE id = :change",
        "DELETE FROM factor_definition_versions WHERE id = :version",
    ],
)
def test_lineage_and_authored_history_refuse_direct_rewrites(design, mutation):
    engine, ids = design
    with engine.connect() as connection:
        with pytest.raises(IntegrityError):
            with connection.begin():
                connection.execute(text(mutation), ids)


@pytest.mark.parametrize("mismatch", ["workspace", "experiment", "kind", "typed_value"])
def test_design_children_cannot_contradict_their_parents(design, mismatch):
    engine, ids = design
    with Session(engine) as db:
        with pytest.raises(IntegrityError):
            if mismatch == "kind":
                db.add(
                    FactorDefinitionVersion(
                        workspace_id=ids["workspace"],
                        experiment_id=ids["experiment"],
                        factor_id=ids["factor"],
                        version=2,
                        name="pH",
                        kind="categorical",
                        levels=["A"],
                    )
                )
            else:
                db.add(
                    ConditionAssignment(
                        workspace_id=ids["foreign_workspace"]
                        if mismatch == "workspace"
                        else ids["workspace"],
                        experiment_id=ids["other_experiment"]
                        if mismatch == "experiment"
                        else ids["experiment"],
                        unit_id=ids["unit"],
                        factor_id=ids["factor"],
                        factor_version_id=ids["version"],
                        kind="planned",
                        value_numeric=None if mismatch == "typed_value" else 7,
                        value_categorical="A" if mismatch == "typed_value" else None,
                        actor_name="Test",
                        change_id=ids["change"],
                    )
                )
            db.commit()
        db.rollback()


@pytest.mark.parametrize("first_writer", ["run", "unit"])
def test_run_home_and_binding_are_serialized_from_both_sides(design, first_writer):
    engine, ids = design
    run_move = text("UPDATE runs SET experiment_id = :other_experiment WHERE id = :run")
    unit_bind = text("UPDATE experiment_design_units SET current_run_id = :run WHERE id = :unit")

    def move(db):
        db.execute(run_move, ids)

    def bind(db):
        db.execute(unit_bind, ids)
        db.execute(
            text("""
            INSERT INTO experiment_unit_bindings (workspace_id, experiment_id, unit_id, run_id)
            VALUES (:workspace, :experiment, :unit, :run)
        """),
            ids,
        )

    first, second = (move, bind) if first_writer == "run" else (bind, move)
    steps = [
        SessionStep("first", "write"),
        SessionStep("second", "blocked"),
        SessionStep("first", "commit"),
        SessionStep("second", "contradiction"),
    ]
    with PostgresSessionBarrier(
        engine, session_names=["first", "second"], steps=steps, timeout_seconds=0.15
    ) as barrier:
        barrier.step("first", "write", first)

        def blocked(db):
            with pytest.raises(DBAPIError) as caught:
                second(db)
            assert caught.value.orig.sqlstate in {"55P03", "57014"}
            db.rollback()

        barrier.step("second", "blocked", blocked)
        barrier.step("first", "commit", lambda db: db.commit())

        def contradiction(db):
            with pytest.raises(IntegrityError) as caught:
                second(db)
            assert caught.value.orig.sqlstate == "23514"
            db.rollback()

        barrier.step("second", "contradiction", contradiction)


@pytest.mark.parametrize(
    "value, accepted",
    [
        ("123456789012345678901", True),
        ("12345678901234567890123456789012345678", True),
        ("12345678901234567890.123456789012345678", True),
        ("123456789012345678901234567890123456789", False),
        ("0.1234567890123456789", False),
        ("NaN", False),
        ("Infinity", False),
        ("-Infinity", False),
    ],
)
def test_condition_numeric_storage_preserves_precision_without_rounding(design, value, accepted):
    from decimal import Decimal

    engine, ids = design
    assignment_id = uuid4()
    with Session(engine) as db:
        db.add(
            ConditionAssignment(
                id=assignment_id,
                workspace_id=ids["workspace"],
                experiment_id=ids["experiment"],
                unit_id=ids["unit"],
                factor_id=ids["factor"],
                factor_version_id=ids["version"],
                kind="planned",
                value_numeric=Decimal(value),
                actor_name="Actor",
                change_id=ids["change"],
            )
        )
        if accepted:
            db.commit()
            assert db.get(ConditionAssignment, assignment_id).value_numeric == Decimal(value)
        else:
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()


@pytest.mark.parametrize("mutation", ["pointer_only", "interval_only", "clear_only", "close_only"])
def test_binding_correspondence_rejects_partial_publication(design, mutation):
    engine, ids = design
    pointer = text("UPDATE experiment_design_units SET current_run_id = :run WHERE id = :unit")
    interval = text("""
        INSERT INTO experiment_unit_bindings (workspace_id, experiment_id, unit_id, run_id)
        VALUES (:workspace, :experiment, :unit, :run)
    """)
    if mutation in {"clear_only", "close_only"}:
        with engine.begin() as connection:
            connection.execute(pointer, ids)
            connection.execute(interval, ids)
    with pytest.raises(IntegrityError) as caught:
        with engine.begin() as connection:
            if mutation == "pointer_only":
                connection.execute(pointer, ids)
            elif mutation == "interval_only":
                connection.execute(interval, ids)
            elif mutation == "clear_only":
                connection.execute(
                    text(
                        "UPDATE experiment_design_units SET current_run_id = NULL WHERE id = :unit"
                    ),
                    ids,
                )
            else:
                connection.execute(
                    text("""
                    UPDATE experiment_unit_bindings SET unbound_at = CURRENT_TIMESTAMP,
                        unbound_change_id = :change WHERE unit_id = :unit
                """),
                    ids,
                )
    assert caught.value.orig.sqlstate == "23514"


def test_two_units_cannot_publish_the_same_execution_binding(design):
    engine, ids = design
    other_unit = uuid4()
    with engine.begin() as connection:
        connection.execute(
            text("""
            INSERT INTO experiment_design_units (id, workspace_id, experiment_id, position)
            VALUES (:id, :workspace, :experiment, 2)
        """),
            {**ids, "id": other_unit},
        )
    steps = [
        SessionStep("first", "bind"),
        SessionStep("second", "blocked"),
        SessionStep("first", "commit"),
        SessionStep("second", "conflict"),
    ]
    with PostgresSessionBarrier(
        engine, session_names=["first", "second"], steps=steps, timeout_seconds=0.15
    ) as barrier:

        def bind(db, unit_id):
            db.execute(
                text("UPDATE experiment_design_units SET current_run_id = :run WHERE id = :target"),
                {**ids, "target": unit_id},
            )
            db.execute(
                text("""
                INSERT INTO experiment_unit_bindings (workspace_id, experiment_id, unit_id, run_id)
                VALUES (:workspace, :experiment, :target, :run)
            """),
                {**ids, "target": unit_id},
            )

        barrier.step("first", "bind", lambda db: bind(db, ids["unit"]))

        def blocked(db):
            with pytest.raises(DBAPIError) as caught:
                bind(db, other_unit)
            assert caught.value.orig.sqlstate in {"55P03", "57014"}
            db.rollback()

        barrier.step("second", "blocked", blocked)
        barrier.step("first", "commit", lambda db: db.commit())

        def conflict(db):
            with pytest.raises(IntegrityError) as caught:
                bind(db, other_unit)
            assert caught.value.orig.sqlstate == "23505"
            db.rollback()

        barrier.step("second", "conflict", conflict)


def test_reference_overlap_is_guarded_from_both_writers_and_removal_is_retained(design):
    engine, ids = design
    reference_id = uuid4()
    insert = text("""
        INSERT INTO experiment_reference_runs (id,workspace_id,experiment_id,run_id,label,position,added_change_id)
        VALUES (:reference,:workspace,:experiment,:run,'Benchmark',1,:change)
    """)
    values = {**ids, "reference": reference_id}
    with Session(engine) as db:
        db.execute(text("CREATE TEMP TABLE runs (id uuid,experiment_id uuid) ON COMMIT DROP"))
        db.execute(text("INSERT INTO pg_temp.runs VALUES (:run,NULL)"), ids)
        db.execute(text("SET LOCAL search_path = pg_temp, public"))
        with pytest.raises(IntegrityError) as caught:
            db.execute(insert, values)
            db.commit()
        assert caught.value.orig.sqlstate == "23514"
        db.rollback()

        db.execute(text("UPDATE runs SET experiment_id=NULL WHERE id=:run"), ids)
        db.execute(insert, values)
        db.commit()
        for statement in (
            "UPDATE runs SET experiment_id=:experiment WHERE id=:run",
            "UPDATE experiment_reference_runs SET label='Relabeled' WHERE id=:reference",
            "DELETE FROM experiment_reference_runs WHERE id=:reference",
        ):
            with pytest.raises(IntegrityError) as caught:
                db.execute(text(statement), values)
                db.commit()
            assert caught.value.orig.sqlstate == "23514"
            db.rollback()
        db.execute(text("UPDATE experiment_reference_runs SET removed_at=CURRENT_TIMESTAMP,removed_change_id=:change WHERE id=:reference"), values)
        db.execute(text("UPDATE runs SET experiment_id=:experiment WHERE id=:run"), ids)
        db.commit()
        with pytest.raises(IntegrityError):
            db.execute(text("UPDATE experiment_reference_runs SET removed_at=NULL,removed_change_id=NULL WHERE id=:reference"), values)
        db.rollback()


@pytest.mark.parametrize("contradiction", ["missing_parent", "foreign_parent", "record_revision", "context_revision"])
def test_receipt_result_associations_reject_initial_parent_and_revision_contradictions(design, contradiction):
    from app.models.domain import CommandReceipt, CommandReceiptExperiment

    engine, ids = design
    receipt_id, hidden_parent = uuid4(), uuid4()
    with Session(engine) as db:
        if contradiction == "foreign_parent":
            db.add(Experiment(id=hidden_parent, workspace_id=ids["foreign_workspace"], name="Foreign study"))
            db.commit()
        move = contradiction.endswith("parent")
        db.add(CommandReceipt(
            id=receipt_id, workspace_id=ids["workspace"], principal_id=uuid4(), principal_type="user",
            operation="experiment.runs.move" if move else "experiment.update", idempotency_key="contradiction-test",
            request_hash="0" * 64, status_code=200, result_kind="experiment_move" if move else "experiment",
            result_id=receipt_id if move else ids["experiment"], experiment_id=None if move else ids["experiment"],
            result_record_revision=None if move else 0, result_context_revision=None if move else 0,
            result_experiment_ids=sorted([ids["experiment"], hidden_parent]) if move else None,
        ))
        db.add(CommandReceiptExperiment(
            receipt_id=receipt_id, experiment_id=ids["experiment"], workspace_id=ids["workspace"],
            record_revision=1 if contradiction == "record_revision" else 0,
            context_revision=1 if contradiction == "context_revision" else 0,
        ))
        with pytest.raises(IntegrityError) as caught:
            db.commit()
        assert caught.value.orig.sqlstate == "23514"
