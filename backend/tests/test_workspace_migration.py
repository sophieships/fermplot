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
    command.upgrade(config, "head")

    engine = create_engine(database_url)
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
                text("SELECT id, name FROM roles ORDER BY name")
            ).all()
        assert [name for _, name in roles] == [
            "admin",
            "scientist",
            "technician",
            "viewer",
        ]

        first_role_ids = {name: role_id for role_id, name in roles}
        command.downgrade(config, "0005_audit_target_type_assay")
        command.upgrade(config, "head")
        with engine.connect() as connection:
            second_role_ids = {
                name: role_id
                for role_id, name in connection.execute(
                    text("SELECT id, name FROM roles")
                )
            }
        assert second_role_ids == first_role_ids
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
        "measurement",
        "analysis",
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
                INSERT INTO measurements (
                    id, file_id, run_id, measurement_type_id, time_hours,
                    value_numeric
                )
                VALUES (
                    :id, :file_id, :run_id, :measurement_type_id, 0, 1
                )
                """
            ),
            {
                "id": ids["measurement"],
                "file_id": ids["file"],
                "run_id": ids["run"],
                "measurement_type_id": measurement_type_id,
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

    command.downgrade(config, "0005_audit_target_type_assay")
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM runs")).scalar_one() == 1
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
