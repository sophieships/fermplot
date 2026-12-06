"""Upgrade populated experiments without assuming the current convention was version one."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.models.domain import (
    Experiment,
    ExperimentDesignUnit,
    ExperimentResponseDefinition,
    FactorDefinition,
    Run,
    Workspace,
)
from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration


def test_backfill_pins_only_experiments_with_existing_design_responses_or_runs(guarded_database):
    target = prepared_target(guarded_database, "analysis_plans", "quality_rules_20261205_01")
    engine = create_engine(target.migration_database_url)
    workspace_id = uuid4()
    ids = {key: uuid4() for key in ("empty", "factor", "unit", "response", "run")}
    try:
        with Session(engine) as db:
            db.add(Workspace(id=workspace_id, name="Planning lab", slug="planning-lab"))
            db.flush()
            db.add_all(
                Experiment(id=experiment_id, workspace_id=workspace_id, name=name)
                for name, experiment_id in ids.items()
            )
            db.flush()
            db.add_all(
                [
                    FactorDefinition(
                        workspace_id=workspace_id,
                        experiment_id=ids["factor"],
                        name="pH",
                        kind="numeric",
                        position=1,
                    ),
                    ExperimentDesignUnit(
                        workspace_id=workspace_id,
                        experiment_id=ids["unit"],
                        sample_role="control",
                        position=1,
                    ),
                    ExperimentResponseDefinition(
                        workspace_id=workspace_id,
                        experiment_id=ids["response"],
                        label="Titer",
                        position=1,
                        objective="maximize",
                        is_primary=True,
                    ),
                    Run(workspace_id=workspace_id, experiment_id=ids["run"], name="Home run"),
                    Run(workspace_id=workspace_id, name="Unassigned run"),
                ]
            )
            db.execute(
                text("""
                INSERT INTO analysis_convention_versions (version, document, document_digest, reason, actor_name)
                SELECT 2, document, document_digest, 'Updated review', 'Reviewer'
                FROM analysis_convention_versions WHERE version = 1
            """)
            )
            db.commit()

        result = _alembic(target, "upgrade", "head")
        assert result.returncode == 0, result.stderr
        with engine.connect() as connection:
            rows = connection.execute(
                text("""
                SELECT p.experiment_id, p.workspace_id, p.revision, p.cause, p.first_use_operation,
                       p.document, v.version, p.change_id
                FROM experiment_analysis_plan_revisions p
                JOIN analysis_convention_versions v ON v.id = p.convention_version_id
            """)
            ).all()
        assert {row.experiment_id for row in rows} == {
            ids["factor"],
            ids["unit"],
            ids["response"],
            ids["run"],
        }
        assert len(rows) == 4
        for row in rows:
            assert row.workspace_id == workspace_id
            assert (row.revision, row.cause, row.first_use_operation) == (
                1,
                "first_use",
                "backfill",
            )
            assert row.document == {"schema_version": 1} and row.version == 1
            assert row.change_id is None
    finally:
        engine.dispose()
