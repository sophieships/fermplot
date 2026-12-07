"""Upgrade populated experiments without assuming the current convention was version one."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from tests.analysis_plan_fixtures import study as study
from tests.migration_fixtures import _alembic, prepared_target
from tests.planning_fixtures import _design_edit, _design_seed
from tests.planning_fixtures import planning as planning
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = pytest.mark.integration


@pytest.mark.usefixtures("pre_balance_manifest_schema")
def test_factor_coding_migration_replays_without_rewriting_existing_plans(
    planning, guarded_database
):
    client, _, _ = planning
    experiment, (factor, _), _ = _design_seed(client)
    path = f"/api/experiments/{experiment}/analysis-plan"
    upgraded = _alembic(guarded_database, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr
    before = client.get(path).json()["current"]
    for operation, revision in (("downgrade", "run_gas_sources_20261206"), ("upgrade", "head")):
        result = _alembic(guarded_database, operation, revision)
        assert result.returncode == 0, result.stdout + result.stderr
    assert client.get(path).json()["current"] == before
    document = {
        "schema_version": 1,
        "factor_codings": [{"factor_id": factor["id"], "coding": "categories"}],
    }
    updated = _design_edit(client, experiment, "analysis-plan", {"document": document})
    assert updated.status_code == 200, updated.text
    refused = _alembic(guarded_database, "downgrade", "run_gas_sources_20261206")
    assert refused.returncode != 0
    assert "Authored analysis plan factor codings require a backup" in refused.stderr
    assert client.get(path).json()["current"]["document"] == document


def test_backfill_pins_only_experiments_with_existing_design_responses_or_runs(guarded_database):
    target = prepared_target(guarded_database, "analysis_plans", "quality_rules_20261205_01")
    engine = create_engine(target.migration_database_url)
    workspace_id = uuid4()
    ids = {key: uuid4() for key in ("empty", "factor", "unit", "response", "run")}
    try:
        with engine.begin() as connection:
            connection.execute(
                text("""
                INSERT INTO workspaces (id, name, slug)
                VALUES (:workspace, 'Planning lab', 'planning-lab')
                """),
                {"workspace": workspace_id},
            )
            connection.execute(
                text("""
                INSERT INTO experiments (id, workspace_id, name) VALUES (:id, :workspace, :name)
                """),
                [
                    {"id": experiment_id, "workspace": workspace_id, "name": name}
                    for name, experiment_id in ids.items()
                ],
            )
            connection.execute(
                text("""
                INSERT INTO factor_definitions (workspace_id, experiment_id, name, kind, position)
                VALUES (:workspace, :factor, 'pH', 'numeric', 1)
                """),
                {"workspace": workspace_id, "factor": ids["factor"]},
            )
            connection.execute(
                text("""
                INSERT INTO experiment_design_units (workspace_id, experiment_id, sample_role, position)
                VALUES (:workspace, :unit, 'control', 1)
                """),
                {"workspace": workspace_id, "unit": ids["unit"]},
            )
            connection.execute(
                text("""
                INSERT INTO experiment_response_definitions
                    (workspace_id, experiment_id, label, position, objective, is_primary)
                VALUES (:workspace, :response, 'Titer', 1, 'maximize', true)
                """),
                {"workspace": workspace_id, "response": ids["response"]},
            )
            connection.execute(
                text("""
                INSERT INTO runs (workspace_id, experiment_id, name)
                VALUES (:workspace, :run, 'Home run'), (:workspace, NULL, 'Unassigned run')
                """),
                {"workspace": workspace_id, "run": ids["run"]},
            )
            connection.execute(
                text("""
                INSERT INTO analysis_convention_versions (version, document, document_digest, reason, actor_name)
                SELECT 3, document, document_digest, 'Updated review', 'Reviewer'
                FROM analysis_convention_versions WHERE version = 1
                """)
            )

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


@pytest.mark.usefixtures("pre_balance_manifest_schema")
def test_equivalence_storage_replays_without_changing_existing_plans(planning, guarded_database):
    client, _, _ = planning
    experiment, _, _ = _design_seed(client)
    path = f"/api/experiments/{experiment}/analysis-plan"
    upgraded = _alembic(guarded_database, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr
    before = client.get(path).json()["current"]
    for operation, revision in (("downgrade", "titer_bases_20261206"), ("upgrade", "head")):
        result = _alembic(guarded_database, operation, revision)
        assert result.returncode == 0, result.stdout + result.stderr
    assert client.get(path).json()["current"] == before


def test_response_limit_migration_preserves_plans_and_refuses_to_drop_authored_limits(
    study, guarded_database
):
    path = study.root + "/analysis-plan"
    before = study.client.get(path).json()
    parent = "balance_manifests_20261207"
    for action, revision in (("downgrade", parent), ("upgrade", "head")):
        result = _alembic(guarded_database, action, revision)
        assert result.returncode == 0, result.stderr
    assert study.client.get(path).json()["current"] == before["current"]

    [response] = before["equivalence_responses"]
    study.write(
        "PUT",
        "/analysis-plan",
        {
            "document": {
                "schema_version": 1,
                "response_limits": [{"response_id": response["id"], "upper": 5}],
            }
        },
    )
    refused = _alembic(guarded_database, "downgrade", parent)
    assert refused.returncode != 0
    assert "Authored analysis plan response limits require a backup" in refused.stderr
    [limit] = study.client.get(path).json()["current"]["document"]["response_limits"]
    assert limit["upper"] == 5
