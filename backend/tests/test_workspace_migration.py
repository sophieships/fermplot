"""Integration coverage for the workspace ownership migration."""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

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
