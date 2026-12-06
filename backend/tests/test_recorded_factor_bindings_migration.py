"""Upgrade recorded factor evidence and enforce its binding at the database."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.models.domain import ExperimentDesignUnit, ExperimentUnitBinding
from tests.migration_fixtures import _alembic, _refused
from tests.study_design_fixtures import design as design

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
                    "between",
                    "next_open",
                    "corrected",
                    "next_run",
                    "next_binding",
                    "first_binding",
                    "pre_binding_recorded",
                    "first_recorded",
                    "between_bindings_recorded",
                    "second_recorded",
                    "gap_factor",
                    "gap_version",
                    "legacy_unit",
                    "legacy_run",
                    "legacy_binding",
                    "legacy_recorded",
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
                    ("between", "experiment.conditions.edit"),
                    ("next_open", "experiment.runs.bind"),
                    ("corrected", "experiment.conditions.edit"),
                ],
                start=2,
            ):
                connection.execute(
                    change, {**ids, "id": ids[key], "operation": operation, "revision": revision}
                )
            connection.execute(
                text("""
                INSERT INTO runs (id, workspace_id, experiment_id, name)
                VALUES (:next_run, :workspace, :experiment, 'Replacement'),
                       (:legacy_run, :workspace, :experiment, 'Legacy run')
            """),
                ids,
            )
            connection.execute(
                text("""
                INSERT INTO experiment_design_units (id, workspace_id, experiment_id, position, current_run_id)
                VALUES (:legacy_unit, :workspace, :experiment, 2, :legacy_run)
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
                       (:next_binding, :workspace, :experiment, :unit, :next_run, now(), :next_open, NULL, NULL),
                       (:legacy_binding, :workspace, :experiment, :legacy_unit, :legacy_run, NULL, NULL, NULL, NULL)
            """),
                ids,
            )
            connection.execute(
                text("""
                INSERT INTO factor_definitions (id, workspace_id, experiment_id, name, kind, position)
                VALUES (:gap_factor, :workspace, :experiment, 'Dose', 'numeric', 2)
            """),
                ids,
            )
            connection.execute(
                text("""
                INSERT INTO factor_definition_versions
                    (id,workspace_id,experiment_id,factor_id,name,kind,version,dimensionless)
                VALUES (:gap_version,:workspace,:experiment,:gap_factor,'Dose','numeric',1,true)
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
                    (:pre_binding_recorded, :workspace, :experiment, :unit, :factor, :version, 'recorded',
                     7.100000000000000001, 'Run log', 'Original reading', 'Scientist', :early, now(), :observed),
                    (:first_recorded, :workspace, :experiment, :unit, :factor, :version, 'recorded',
                     7.3, 'Run log', 'First run reading', 'Scientist', :observed, now(), :corrected),
                    (:between_bindings_recorded, :workspace, :experiment, :unit, :gap_factor, :gap_version, 'recorded',
                     2.0, 'Detached log', NULL, 'Scientist', :between, NULL, NULL),
                    (:second_recorded, :workspace, :experiment, :unit, :factor, :version, 'recorded',
                     8.2, 'Replacement run log', 'Correction', 'Scientist', :corrected, NULL, NULL),
                    (:legacy_recorded, :workspace, :experiment, :legacy_unit, :factor, :version, 'recorded',
                     6.8, 'Legacy run log', NULL, 'Scientist', :early, NULL, NULL),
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
                SELECT id, binding_id, value_numeric::text, superseded_by_change_id FROM condition_assignments
            """)
            ).all()
            assert set(assignments) == {
                (ids["first_recorded"], ids["first_binding"], "7.3", ids["corrected"]),
                (ids["second_recorded"], ids["next_binding"], "8.2", None),
                (ids["legacy_recorded"], ids["legacy_binding"], "6.8", None),
                (ids["planned"], None, "7.5", None),
            }
            original = connection.execute(
                text("""
                SELECT id, assignment->>'value_numeric', assignment->>'reason',
                       assignment->>'superseded_by_change_id' FROM condition_assignments_quarantine
            """)
            ).all()
            assert set(original) == {
                (
                    ids["pre_binding_recorded"],
                    "7.100000000000000001",
                    "Original reading",
                    str(ids["observed"]),
                ),
                (ids["between_bindings_recorded"], "2.0", None, None),
            }
        rewrite = (
            "UPDATE condition_assignments SET binding_id = :next_binding WHERE id = :first_recorded"
        )
        assert _refused(engine, rewrite, ids)[0] == "23514"
        downgrade = _alembic(guarded_database, "downgrade", "product_aliases_20261205_01")
        assert downgrade.returncode != 0
        assert "Downgrade would discard recorded factor evidence" in downgrade.stderr
    finally:
        engine.dispose()
