"""Integration coverage for the unit normalization migration."""

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def _alembic_config(db_url: str) -> Config:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", db_url)
    return config


@pytest.mark.integration
def test_unit_normalization_baseline_upgrade_and_downgrade(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    """Should include unit normalization fields in the v0.1 baseline."""
    db_url = guarded_database.migration_database_url
    engine = create_engine(db_url)
    monkeypatch.setenv("DATABASE_URL", db_url)

    try:
        command.downgrade(_alembic_config(db_url), "base")
        command.upgrade(_alembic_config(db_url), "head")

        inspector = inspect(engine)
        unit_columns = {column["name"] for column in inspector.get_columns("units")}
        normalized_columns = {
            column["name"] for column in inspector.get_columns("measurements_normalized")
        }
        normalized_foreign_keys = {
            foreign_key["name"]
            for foreign_key in inspector.get_foreign_keys("measurements_normalized")
        }

        assert "conversion_offset" in unit_columns
        assert {"original_value", "original_unit_id"}.issubset(normalized_columns)
        assert "fk_measurements_normalized_original_unit_id_units" in normalized_foreign_keys

        command.downgrade(_alembic_config(db_url), "base")

        downgraded_inspector = inspect(engine)
        assert "units" not in downgraded_inspector.get_table_names()
        assert "measurements_normalized" not in downgraded_inspector.get_table_names()
    finally:
        engine.dispose()
        monkeypatch.delenv("DATABASE_URL", raising=False)
