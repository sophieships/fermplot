"""Earlier revisions retain their original digest across model selection upgrades."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.core.digests import ARTIFACT_V1, canonical_digest
from app.models.analysis_plans import ExperimentAnalysisPlanRevision
from app.services.analysis_plan_documents import analysis_plan_document
from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration
_PREVIOUS = "analysis_plan_controls_20261221"


def test_upgrade_and_downgrade_keep_earlier_codings_and_document_digest(guarded_database):
    target = prepared_target(guarded_database, "plan_pairs", _PREVIOUS)
    engine = create_engine(target.migration_database_url)
    first = uuid4()
    revision = uuid4()
    document = {
        "schema_version": 1,
        "effects_model": "two_factor_interactions",
        "factor_codings": [{"factor_id": str(first), "coding": "categories"}],
    }
    try:
        with engine.begin() as db:
            experiment, workspace = db.execute(
                text("""
                INSERT INTO experiments (workspace_id, name)
                SELECT id, 'Screen' FROM workspaces ORDER BY slug LIMIT 1
                RETURNING id, workspace_id
            """)
            ).one()
            values = {
                "experiment": experiment,
                "workspace": workspace,
                "first": first,
                "revision": revision,
                "digest": canonical_digest(document, ARTIFACT_V1),
            }
            db.execute(
                text("""
                    INSERT INTO factor_definitions (id, experiment_id, workspace_id, name, kind, position)
                    VALUES (:first, :experiment, :workspace, 'Feed', 'categorical', 1)
                """),
                values,
            )
            db.execute(
                text("""
                    INSERT INTO experiment_analysis_plan_factor_codings
                        (plan_revision_id, experiment_id, workspace_id, factor_id, coding)
                    VALUES (:revision, :experiment, :workspace, :first, 'categories')
                """),
                values,
            )
            db.execute(
                text("""
                    INSERT INTO experiment_analysis_plan_revisions
                        (id, experiment_id, workspace_id, revision, document, document_digest,
                         convention_version_id, cause, first_use_operation, after_results,
                         results_evidence, correction)
                    SELECT :revision, :experiment, :workspace, 1,
                           '{"schema_version": 1, "effects_model": "two_factor_interactions"}',
                           :digest, id, 'first_use', 'backfill', false, '{}', false
                    FROM analysis_convention_versions WHERE version = 1
                """),
                values,
            )
        upgraded = _alembic(target, "upgrade", "effects_model_factors_20261218")
        assert upgraded.returncode == 0, upgraded.stderr
        with Session(engine) as db:
            plan = db.get_one(ExperimentAnalysisPlanRevision, revision)
            restored = analysis_plan_document(plan).model_dump(mode="json")
            assert restored == document
            assert canonical_digest(restored, ARTIFACT_V1) == plan.document_digest

        previous = _alembic(target, "downgrade", _PREVIOUS)
        assert previous.returncode == 0, previous.stderr
        with engine.connect() as db:
            assert db.execute(
                text("""
                    SELECT factor_id, coding
                    FROM experiment_analysis_plan_factor_codings
                    WHERE plan_revision_id = :revision ORDER BY factor_id
                """),
                values,
            ).all() == [(first, "categories")]
    finally:
        engine.dispose()
