"""Integration coverage for the workspace ownership migration."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

QUARANTINE_ID = "00000000-0000-4000-8000-000000000099"

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def _alembic_config(database_url: str) -> Config:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", database_url)
    return config


def _column_names(inspector, table_name: str) -> set[str]:
    return {column["name"] for column in inspector.get_columns(table_name)}


@pytest.mark.integration
def test_workspace_schema_upgrades_from_pre_workspace_head(guarded_database):
    database_url = guarded_database.migration_database_url
    config = _alembic_config(database_url)
    command.downgrade(config, "0005_audit_target_type_assay")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(
            text(
                """
                UPDATE roles
                SET description = 'Custom platform administrator'
                WHERE name = 'admin'
                """
            )
        )
    command.upgrade(config, "head")

    inspector = inspect(engine)
    try:
        assert {"workspaces", "workspace_memberships"} <= set(
            inspector.get_table_names()
        )
        for table_name in (
            "experiments",
            "runs",
            "uploaded_files",
            "data_sources",
            "measurements",
            "analysis_runs",
            "curation_actions",
        ):
            assert "workspace_id" in _column_names(inspector, table_name)

        with engine.connect() as connection:
            roles = connection.execute(
                text("SELECT id, name, description FROM roles ORDER BY name")
            ).all()
        assert [name for _, name, _ in roles] == [
            "admin",
            "scientist",
            "technician",
            "viewer",
        ]
        assert next(
            description
            for _, name, description in roles
            if name == "admin"
        ) == "Custom platform administrator"

        first_role_ids = {name: role_id for role_id, name, _ in roles}
        command.downgrade(config, "0005_audit_target_type_assay")
        command.upgrade(config, "head")
        with engine.connect() as connection:
            second_roles = connection.execute(
                text("SELECT id, name, description FROM roles")
            ).all()
        second_role_ids = {
            name: role_id for role_id, name, _ in second_roles
        }
        assert second_role_ids == first_role_ids
        assert next(
            description
            for _, name, description in second_roles
            if name == "admin"
        ) == "Custom platform administrator"
    finally:
        engine.dispose()


@pytest.mark.integration
def test_legacy_rows_are_backfilled_only_to_quarantine(guarded_database):
    database_url = guarded_database.migration_database_url
    config = _alembic_config(database_url)
    command.downgrade(config, "0005_audit_target_type_assay")
    engine = create_engine(database_url)

    ids = {name: uuid4() for name in (
        "experiment",
        "run",
        "file",
        "source",
        "job",
        "mapping",
        "raw",
        "normalized",
        "measurement",
        "analysis",
        "result",
        "derived",
        "event",
        "phase",
        "sample",
        "assay",
        "curation",
    )}
    with engine.begin() as connection:
        measurement_type_id = connection.execute(
            text("SELECT id FROM measurement_types ORDER BY code LIMIT 1")
        ).scalar_one()
        connection.execute(
            text("INSERT INTO experiments (id, name) VALUES (:id, 'Legacy Experiment')"),
            {"id": ids["experiment"]},
        )
        connection.execute(
            text(
                """
                INSERT INTO runs (id, experiment_id, name)
                VALUES (:id, :experiment_id, 'Legacy Run')
                """
            ),
            {"id": ids["run"], "experiment_id": ids["experiment"]},
        )
        connection.execute(
            text(
                """
                INSERT INTO uploaded_files (id, filename, file_size)
                VALUES (:id, 'legacy.csv', 10)
                """
            ),
            {"id": ids["file"]},
        )
        connection.execute(
            text(
                """
                INSERT INTO data_sources (
                    id, run_id, uploaded_file_id, source_type, source_name
                )
                VALUES (
                    :id, :run_id, :file_id, 'csv_upload', 'legacy.csv'
                )
                """
            ),
            {
                "id": ids["source"],
                "run_id": ids["run"],
                "file_id": ids["file"],
            },
        )
        connection.execute(
            text(
                """
                INSERT INTO ingestion_jobs (id, data_source_id)
                VALUES (:id, :source_id)
                """
            ),
            {"id": ids["job"], "source_id": ids["source"]},
        )
        connection.execute(
            text(
                """
                INSERT INTO metric_mappings (
                    id, data_source_id, column_name, measurement_type_id,
                    resolution_method
                )
                VALUES (
                    :id, :source_id, 'value', :measurement_type_id, 'exact'
                )
                """
            ),
            {
                "id": ids["mapping"],
                "source_id": ids["source"],
                "measurement_type_id": measurement_type_id,
            },
        )
        connection.execute(
            text(
                """
                INSERT INTO measurements_raw (
                    id, job_id, data_source_id, row_index, column_name
                )
                VALUES (:id, :job_id, :source_id, 0, 'value')
                """
            ),
            {
                "id": ids["raw"],
                "job_id": ids["job"],
                "source_id": ids["source"],
            },
        )
        connection.execute(
            text(
                """
                INSERT INTO measurements_normalized (
                    id, raw_measurement_id, job_id, data_source_id,
                    measurement_type_id, metric_mapping_id, time_hours,
                    value_numeric
                )
                VALUES (
                    :id, :raw_id, :job_id, :source_id,
                    :measurement_type_id, :mapping_id, 0, 1
                )
                """
            ),
            {
                "id": ids["normalized"],
                "raw_id": ids["raw"],
                "job_id": ids["job"],
                "source_id": ids["source"],
                "measurement_type_id": measurement_type_id,
                "mapping_id": ids["mapping"],
            },
        )
        connection.execute(
            text(
                """
                INSERT INTO measurements (
                    id, file_id, run_id, measurement_type_id, time_hours,
                    value_numeric, normalized_measurement_id
                )
                VALUES (
                    :id, :file_id, :run_id, :measurement_type_id, 0, 1,
                    :normalized_id
                )
                """
            ),
            {
                "id": ids["measurement"],
                "file_id": ids["file"],
                "run_id": ids["run"],
                "measurement_type_id": measurement_type_id,
                "normalized_id": ids["normalized"],
            },
        )
        connection.execute(
            text(
                """
                INSERT INTO analysis_runs (
                    id, uploaded_file_id, run_id, analysis_type, method_version
                )
                VALUES (
                    :id, :file_id, :run_id, 'growth', 'v1'
                )
                """
            ),
            {
                "id": ids["analysis"],
                "file_id": ids["file"],
                "run_id": ids["run"],
            },
        )
        connection.execute(
            text(
                """
                INSERT INTO analysis_results (
                    id, analysis_run_id, result_type, measurement_type_id
                )
                VALUES (:id, :analysis_id, 'scalar', :measurement_type_id)
                """
            ),
            {
                "id": ids["result"],
                "analysis_id": ids["analysis"],
                "measurement_type_id": measurement_type_id,
            },
        )
        connection.execute(
            text(
                """
                INSERT INTO derived_metrics (
                    id, run_id, analysis_run_id, analysis_result_id,
                    result_type, method_version, version, lineage_hash
                )
                VALUES (
                    :id, :run_id, :analysis_id, :result_id,
                    'scalar', 'v1', 1, 'legacy-lineage'
                )
                """
            ),
            {
                "id": ids["derived"],
                "run_id": ids["run"],
                "analysis_id": ids["analysis"],
                "result_id": ids["result"],
            },
        )
        connection.execute(
            text(
                """
                INSERT INTO run_events (id, run_id, event_type)
                VALUES (:id, :run_id, 'sample')
                """
            ),
            {"id": ids["event"], "run_id": ids["run"]},
        )
        connection.execute(
            text(
                """
                INSERT INTO process_phases (
                    id, run_id, phase_type, start_event_id
                )
                VALUES (:id, :run_id, 'production', :event_id)
                """
            ),
            {
                "id": ids["phase"],
                "run_id": ids["run"],
                "event_id": ids["event"],
            },
        )
        connection.execute(
            text(
                """
                INSERT INTO samples (
                    id, run_id, data_source_id, sample_code, run_event_id
                )
                VALUES (
                    :id, :run_id, :source_id, 'legacy-sample', :event_id
                )
                """
            ),
            {
                "id": ids["sample"],
                "run_id": ids["run"],
                "source_id": ids["source"],
                "event_id": ids["event"],
            },
        )
        connection.execute(
            text(
                """
                INSERT INTO assay_results (
                    id, sample_id, run_id, data_source_id,
                    measurement_type_id, measurement_id, value_numeric
                )
                VALUES (
                    :id, :sample_id, :run_id, :source_id,
                    :measurement_type_id, :measurement_id, 1
                )
                """
            ),
            {
                "id": ids["assay"],
                "sample_id": ids["sample"],
                "run_id": ids["run"],
                "source_id": ids["source"],
                "measurement_type_id": measurement_type_id,
                "measurement_id": ids["measurement"],
            },
        )
        connection.execute(
            text(
                """
                INSERT INTO curation_actions (id, action_type, actor)
                VALUES (:id, 'mark_invalid', 'legacy-actor')
                """
            ),
            {"id": ids["curation"]},
        )

    command.upgrade(config, "head")
    with engine.connect() as connection:
        quarantine = connection.execute(
            text(
                """
                SELECT id, name, status
                FROM workspaces
                WHERE slug = 'legacy-quarantine'
                """
            )
        ).one()
        assert str(quarantine.id) == QUARANTINE_ID
        assert quarantine.name == "Legacy Quarantine"
        assert quarantine.status == "quarantined"
        assert (
            connection.execute(
                text("SELECT count(*) FROM workspace_memberships")
            ).scalar_one()
            == 0
        )
        for table_name in (
            "experiments",
            "runs",
            "uploaded_files",
            "data_sources",
            "measurements",
            "analysis_runs",
            "curation_actions",
        ):
            assert (
                connection.execute(
                    text(
                        f"""
                        SELECT count(*)
                        FROM {table_name}
                        WHERE workspace_id IS DISTINCT FROM CAST(:workspace_id AS uuid)
                        """
                    ),
                    {"workspace_id": QUARANTINE_ID},
                ).scalar_one()
                == 0
            )
        for table_name in (
            "derived_metrics",
            "process_phases",
            "measurements_raw",
            "measurements_normalized",
            "samples",
            "assay_results",
        ):
            assert connection.execute(
                text(f"SELECT count(*) FROM {table_name}")
            ).scalar_one() == 1

    command.downgrade(config, "0005_audit_target_type_assay")
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM runs")).scalar_one() == 1
    engine.dispose()


@pytest.mark.integration
def test_upgrade_rejects_contradictory_legacy_lineage(guarded_database):
    database_url = guarded_database.migration_database_url
    config = _alembic_config(database_url)
    command.downgrade(config, "0005_audit_target_type_assay")
    engine = create_engine(database_url)
    ids = {name: uuid4() for name in ("run_a", "run_b", "source_a", "source_b", "job")}
    with engine.begin() as connection:
        connection.execute(
            text("INSERT INTO runs (id, name) VALUES (:id, 'Run A')"),
            {"id": ids["run_a"]},
        )
        connection.execute(
            text("INSERT INTO runs (id, name) VALUES (:id, 'Run B')"),
            {"id": ids["run_b"]},
        )
        connection.execute(
            text(
                """
                INSERT INTO data_sources (id, run_id, source_type, source_name)
                VALUES (:id, :run_id, 'csv_upload', 'Source A')
                """
            ),
            {"id": ids["source_a"], "run_id": ids["run_a"]},
        )
        connection.execute(
            text(
                """
                INSERT INTO data_sources (id, run_id, source_type, source_name)
                VALUES (:id, :run_id, 'csv_upload', 'Source B')
                """
            ),
            {"id": ids["source_b"], "run_id": ids["run_b"]},
        )
        connection.execute(
            text(
                """
                INSERT INTO ingestion_jobs (id, data_source_id)
                VALUES (:id, :source_id)
                """
            ),
            {"id": ids["job"], "source_id": ids["source_a"]},
        )
        connection.execute(
            text(
                """
                INSERT INTO measurements_raw (
                    job_id, data_source_id, row_index, column_name
                )
                VALUES (:job_id, :source_id, 0, 'value')
                """
            ),
            {"job_id": ids["job"], "source_id": ids["source_b"]},
        )

    with pytest.raises(RuntimeError, match="contradictory raw measurement lineage"):
        command.upgrade(config, "head")
    assert "workspaces" not in inspect(engine).get_table_names()
    engine.dispose()


@pytest.mark.integration
def test_downgrade_requires_typed_confirmation_for_non_quarantine(
    guarded_database,
    monkeypatch,
):
    database_url = guarded_database.migration_database_url
    config = _alembic_config(database_url)
    engine = create_engine(database_url)
    workspace_id = uuid4()
    with engine.begin() as connection:
        connection.execute(
            text(
                """
                INSERT INTO workspaces (id, slug, name)
                VALUES (:id, 'active-test', 'Active Test')
                """
            ),
            {"id": workspace_id},
        )

    with pytest.raises(RuntimeError, match="ownership downgrade refused"):
        command.downgrade(config, "0005_audit_target_type_assay")

    monkeypatch.setenv("FERMPLOT_ALLOW_WORKSPACE_OWNERSHIP_LOSS", "1")
    monkeypatch.setenv(
        "FERMPLOT_WORKSPACE_DOWNGRADE_CONFIRM",
        "DROP WORKSPACE OWNERSHIP",
    )
    command.downgrade(config, "0005_audit_target_type_assay")
    assert "workspaces" not in inspect(engine).get_table_names()
    engine.dispose()
