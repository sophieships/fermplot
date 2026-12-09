"""Database enforcement of study design and retained planning lineage."""

from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.models.domain import (
    ConditionAssignment,
    Experiment,
    ExperimentDesignUnit,
    ExperimentUnitBinding,
    FactorDefinitionVersion,
)
from tests.migration_fixtures import _refused, postgres_error
from tests.postgres_session_barrier import PostgresSessionBarrier, SessionStep
from tests.study_design_fixtures import design as design

pytestmark = pytest.mark.integration


def test_lineage_and_authored_history_refuse_direct_rewrites(design):
    engine, ids = design
    for mutation in (
        "UPDATE experiment_design_units SET workspace_id = :foreign_workspace WHERE id = :unit",
        "UPDATE experiment_design_units SET experiment_id = :other_experiment WHERE id = :unit",
        "UPDATE factor_definitions SET kind = 'categorical' WHERE id = :factor",
        "UPDATE factor_definition_versions SET name = 'rewritten' WHERE id = :version",
        "UPDATE experiment_changes SET after_snapshot = '{}'::jsonb WHERE id = :change",
        "DELETE FROM experiment_changes WHERE id = :change",
        "DELETE FROM factor_definition_versions WHERE id = :version",
    ):
        _refused(engine, mutation, ids)


@pytest.mark.parametrize("mismatch", ["workspace", "experiment", "kind", "typed_value"])
def test_design_children_cannot_contradict_their_parents(design, mismatch):
    engine, ids = design
    with Session(engine) as db:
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
        with pytest.raises(IntegrityError):
            db.flush()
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
            assert postgres_error(caught.value).sqlstate == "55P03"
            db.rollback()

        barrier.step("second", "blocked", blocked)
        barrier.step("first", "commit", lambda db: db.commit())

        def contradiction(db):
            with pytest.raises(IntegrityError) as caught:
                second(db)
            assert postgres_error(caught.value).sqlstate == "23514"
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
            assert db.get_one(ConditionAssignment, assignment_id).value_numeric == Decimal(value)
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
    statement = {
        "pointer_only": pointer,
        "interval_only": interval,
        "clear_only": text(
            "UPDATE experiment_design_units SET current_run_id = NULL WHERE id = :unit"
        ),
        "close_only": text("""
            UPDATE experiment_unit_bindings SET unbound_at = CURRENT_TIMESTAMP,
                unbound_change_id = :change WHERE unit_id = :unit
        """),
    }[mutation]
    with engine.connect() as connection:
        connection.execute(statement, ids)
        with pytest.raises(IntegrityError) as caught:
            connection.commit()
    assert postgres_error(caught.value).sqlstate == "23514"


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
    point_to_run = text(
        "UPDATE experiment_design_units SET current_run_id = :run WHERE id = :target"
    )
    open_interval = text("""
        INSERT INTO experiment_unit_bindings (workspace_id, experiment_id, unit_id, run_id)
        VALUES (:workspace, :experiment, :target, :run)
    """)
    with PostgresSessionBarrier(
        engine, session_names=["first", "second"], steps=steps, timeout_seconds=0.15
    ) as barrier:

        def bind(db, unit_id):
            db.execute(point_to_run, {**ids, "target": unit_id})
            db.execute(open_interval, {**ids, "target": unit_id})

        barrier.step("first", "bind", lambda db: bind(db, ids["unit"]))

        def blocked(db):
            with pytest.raises(DBAPIError) as caught:
                bind(db, other_unit)
            assert postgres_error(caught.value).sqlstate == "55P03"
            db.rollback()

        barrier.step("second", "blocked", blocked)
        barrier.step("first", "commit", lambda db: db.commit())

        def conflict(db):
            with pytest.raises(IntegrityError) as caught:
                db.execute(point_to_run, {**ids, "target": other_unit})
            assert postgres_error(caught.value).diag.constraint_name == (
                "uq_experiment_design_units_current_run"
            )
            db.rollback()

        barrier.step("second", "conflict", conflict)

    with engine.connect() as connection, pytest.raises(IntegrityError) as caught:
        connection.execute(open_interval, {**ids, "target": other_unit})
    assert postgres_error(caught.value).diag.constraint_name == (
        "uq_experiment_unit_bindings_open_run"
    )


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
        db.execute(insert, values)
        with pytest.raises(IntegrityError) as caught:
            db.commit()
        assert postgres_error(caught.value).sqlstate == "23514"
        db.rollback()

        db.execute(text("UPDATE runs SET experiment_id=NULL WHERE id=:run"), ids)
        db.execute(insert, values)
        db.commit()
        db.execute(text("UPDATE runs SET experiment_id=:experiment WHERE id=:run"), values)
        with pytest.raises(IntegrityError) as caught:
            db.commit()
        assert postgres_error(caught.value).sqlstate == "23514"
        db.rollback()
        for statement in (
            "UPDATE experiment_reference_runs SET label='Relabeled' WHERE id=:reference",
            "DELETE FROM experiment_reference_runs WHERE id=:reference",
        ):
            with pytest.raises(IntegrityError) as caught:
                db.execute(text(statement), values)
            assert postgres_error(caught.value).sqlstate == "23514"
            db.rollback()
        db.execute(
            text(
                "UPDATE experiment_reference_runs SET removed_at=CURRENT_TIMESTAMP,removed_change_id=:change WHERE id=:reference"
            ),
            values,
        )
        db.execute(text("UPDATE runs SET experiment_id=:experiment WHERE id=:run"), ids)
        db.commit()
        with pytest.raises(IntegrityError):
            db.execute(
                text(
                    "UPDATE experiment_reference_runs SET removed_at=NULL,removed_change_id=NULL WHERE id=:reference"
                ),
                values,
            )
        db.rollback()


@pytest.mark.parametrize(
    "contradiction",
    ["missing_parent", "unknown_parent", "foreign_parent", "record_revision", "context_revision"],
)
def test_receipt_result_associations_reject_initial_parent_and_revision_contradictions(
    design, contradiction
):
    from app.models.domain import CommandReceipt, CommandReceiptExperiment

    engine, ids = design
    receipt_id, hidden_parent = uuid4(), uuid4()
    with Session(engine) as db:
        if contradiction in {"missing_parent", "foreign_parent"}:
            db.add(
                Experiment(
                    id=hidden_parent,
                    workspace_id=ids[
                        "foreign_workspace" if contradiction == "foreign_parent" else "workspace"
                    ],
                    name="Second study",
                )
            )
            db.commit()
        move = contradiction.endswith("parent")
        db.add(
            CommandReceipt(
                id=receipt_id,
                workspace_id=ids["workspace"],
                principal_id=uuid4(),
                principal_type="user",
                operation="experiment.runs.move" if move else "experiment.update",
                idempotency_key="contradiction-test",
                request_hash="0" * 64,
                status_code=200,
                result_kind="experiment_move" if move else "experiment",
                result_id=receipt_id if move else ids["experiment"],
                experiment_id=None if move else ids["experiment"],
                result_record_revision=None if move else 0,
                result_context_revision=None if move else 0,
                result_experiment_ids=sorted([ids["experiment"], hidden_parent]) if move else None,
            )
        )
        db.add(
            CommandReceiptExperiment(
                receipt_id=receipt_id,
                experiment_id=ids["experiment"],
                workspace_id=ids["workspace"],
                record_revision=1 if contradiction == "record_revision" else 0,
                context_revision=1 if contradiction == "context_revision" else 0,
            )
        )
        if contradiction in {"unknown_parent", "foreign_parent"}:
            with pytest.raises(IntegrityError, match="every original move parent"):
                db.commit()
        else:
            db.flush()
            message = (
                "receipt must retain every surviving result parent"
                if contradiction == "missing_parent"
                else "ordinary receipt revisions must match its result association"
            )
            with pytest.raises(IntegrityError, match=message):
                db.execute(text("SET CONSTRAINTS trg_receipt_experiments_correspondence IMMEDIATE"))


def test_recorded_assignment_requires_a_binding_to_its_own_unit(design):
    engine, ids = design
    binding, other_unit = uuid4(), uuid4()
    with Session(engine) as db:
        db.get_one(ExperimentDesignUnit, ids["unit"]).current_run_id = ids["run"]
        db.add_all(
            [
                ExperimentUnitBinding(
                    id=binding,
                    workspace_id=ids["workspace"],
                    experiment_id=ids["experiment"],
                    unit_id=ids["unit"],
                    run_id=ids["run"],
                ),
                ExperimentDesignUnit(
                    id=other_unit,
                    workspace_id=ids["workspace"],
                    experiment_id=ids["experiment"],
                    position=2,
                ),
            ]
        )
        db.commit()
    insert = """
        INSERT INTO condition_assignments
            (workspace_id, experiment_id, unit_id, binding_id, factor_id,
             factor_version_id, kind, value_numeric, provenance, actor_name, change_id)
        VALUES (:workspace, :experiment, :unit, :binding, :factor,
                :version, :kind, 7.2, :provenance, 'Scientist', :change)
    """
    recorded = {**ids, "binding": binding, "kind": "recorded", "provenance": "Run log"}
    assert _refused(engine, insert, {**recorded, "unit": other_unit})[0] == "23503"
    assert _refused(engine, insert, {**recorded, "binding": None})[0] == "23514"
    assert (
        _refused(engine, insert, {**recorded, "kind": "planned", "provenance": None})[0] == "23514"
    )
    with engine.begin() as connection:
        connection.execute(text(insert), recorded)


def test_legacy_replicate_labels_cannot_be_written_to_live_design_units(design):
    engine, ids = design
    assert _refused(
        engine,
        "UPDATE experiment_design_units SET replicate_kind = 'technical' WHERE id = :unit",
        ids,
    ) == ("23514", "chk_experiment_design_units_replicate_kind")
