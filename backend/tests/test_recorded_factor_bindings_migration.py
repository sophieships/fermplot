"""Upgrade recorded factor evidence and enforce its binding at the database."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.models.domain import ExperimentDesignUnit, ExperimentUnitBinding
from tests.migration_fixtures import _alembic, _refused
from tests.migration_fixtures import design as design

pytestmark = pytest.mark.integration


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


def test_recorded_assignment_upgrade_uses_the_authored_interval_and_retains_ambiguity(
    design, guarded_database
):
    _, ids = design
    previous = _alembic(guarded_database, "downgrade", "product_aliases_20261205_01")
    assert previous.returncode == 0, previous.stderr
    engine = create_engine(guarded_database.migration_database_url)
    try:
        with engine.begin() as connection:
            ids |= {
                key: uuid4()
                for key in (
                    "early",
                    "open",
                    "observed",
                    "close",
                    "next_open",
                    "next_run",
                    "next_binding",
                    "first_binding",
                    "ambiguous",
                    "recorded",
                    "planned",
                )
            }
            change = text("""
                INSERT INTO experiment_changes
                    (id, workspace_id, experiment_id, operation, actor_name, after_snapshot,
                     record_revision, context_revision, digest)
                VALUES (:id, :workspace, :experiment, :operation, 'Scientist', '{}',
                        :revision, :revision, repeat('0', 64))
            """)
            for revision, (key, operation) in enumerate(
                [
                    ("early", "experiment.conditions.edit"),
                    ("open", "experiment.runs.bind"),
                    ("observed", "experiment.conditions.edit"),
                    ("close", "experiment.runs.unassign"),
                    ("next_open", "experiment.runs.bind"),
                ],
                start=2,
            ):
                connection.execute(
                    change, {**ids, "id": ids[key], "operation": operation, "revision": revision}
                )
            connection.execute(
                text("""
                INSERT INTO runs (id, workspace_id, experiment_id, name)
                VALUES (:next_run, :workspace, :experiment, 'Replacement')
            """),
                ids,
            )
            connection.execute(
                text("""
                UPDATE experiment_design_units SET current_run_id = :next_run WHERE id = :unit
            """),
                ids,
            )
            connection.execute(
                text("""
                INSERT INTO experiment_unit_bindings
                    (id, workspace_id, experiment_id, unit_id, run_id,
                     bound_at, bound_change_id, unbound_at, unbound_change_id)
                VALUES (:first_binding, :workspace, :experiment, :unit, :run, now(), :open, now(), :close),
                       (:next_binding, :workspace, :experiment, :unit, :next_run, now(), :next_open, NULL, NULL)
            """),
                ids,
            )
            connection.execute(
                text("""
                INSERT INTO condition_assignments
                    (id, workspace_id, experiment_id, unit_id, factor_id, factor_version_id, kind,
                     value_numeric, provenance, reason, actor_name, change_id,
                     superseded_at, superseded_by_change_id)
                VALUES
                    (:ambiguous, :workspace, :experiment, :unit, :factor, :version, 'recorded',
                     7.100000000000000001, 'Run log', 'Original reading', 'Scientist', :early, now(), :observed),
                    (:recorded, :workspace, :experiment, :unit, :factor, :version, 'recorded',
                     7.3, 'Run log', 'Correction', 'Scientist', :observed, NULL, NULL),
                    (:planned, :workspace, :experiment, :unit, :factor, :version, 'planned',
                     7.5, NULL, NULL, 'Scientist', :early, NULL, NULL)
            """),
                ids,
            )
        upgraded = _alembic(guarded_database, "upgrade", "head")
        assert upgraded.returncode == 0, upgraded.stderr
        with engine.connect() as connection:
            assignments = connection.execute(
                text("""
                SELECT id, binding_id, value_numeric::text FROM condition_assignments
            """)
            ).all()
            assert set(assignments) == {
                (ids["recorded"], ids["first_binding"], "7.3"),
                (ids["planned"], None, "7.5"),
            }
            original = connection.execute(
                text("""
                SELECT id, assignment->>'value_numeric', assignment->>'reason',
                       assignment->>'superseded_by_change_id' FROM condition_assignments_quarantine
            """)
            ).one()
            assert tuple(original) == (
                ids["ambiguous"],
                "7.100000000000000001",
                "Original reading",
                str(ids["observed"]),
            )
        rewrite = "UPDATE condition_assignments SET binding_id = :next_binding WHERE id = :recorded"
        assert _refused(engine, rewrite, ids)[0] == "23514"
        downgrade = _alembic(guarded_database, "downgrade", "product_aliases_20261205_01")
        assert downgrade.returncode != 0
        assert "Downgrade would discard recorded factor evidence" in downgrade.stderr
    finally:
        engine.dispose()
