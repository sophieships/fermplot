"""Integration test coverage for the metric qualifier migration."""

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

BACKEND_ROOT = Path(__file__).resolve().parents[1]
QUALIFIER_COLUMNS = {"method", "basis", "wavelength", "assay_type"}


def _alembic_config(db_url: str) -> Config:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", db_url)
    return config


def _measurement_type_columns(engine) -> set[str]:
    with engine.connect() as conn:
        return set(
            conn.execute(
                text(
                    """
                    SELECT column_name
                    FROM information_schema.columns
                    WHERE table_name = 'measurement_types'
                    """
                )
            ).scalars()
        )


@pytest.mark.integration
def test_metric_qualifier_baseline_upgrade_and_downgrade(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    """Should include qualifier columns in the v0.1 baseline."""
    db_url = guarded_database.migration_database_url
    engine = create_engine(db_url)
    monkeypatch.setenv("DATABASE_URL", db_url)

    try:
        command.downgrade(_alembic_config(db_url), "base")
        command.upgrade(_alembic_config(db_url), "head")
        assert QUALIFIER_COLUMNS.issubset(_measurement_type_columns(engine))

        command.downgrade(_alembic_config(db_url), "base")
        inspector = inspect(engine)
        assert "measurement_types" not in inspector.get_table_names()
    finally:
        engine.dispose()
        monkeypatch.delenv("DATABASE_URL", raising=False)
