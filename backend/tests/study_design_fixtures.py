"""Study design rows shared by the planning and recorded factor migration tests."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models.domain import (
    Experiment,
    ExperimentChange,
    ExperimentDesignUnit,
    FactorDefinition,
    FactorDefinitionVersion,
    Run,
    Workspace,
)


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
