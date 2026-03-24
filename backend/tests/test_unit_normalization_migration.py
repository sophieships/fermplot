"""Integration coverage for the unit normalization migration."""

from pathlib import Path
from uuid import uuid4

import psycopg
import psycopg.sql
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

BACKEND_ROOT = Path(__file__).resolve().parents[1]
POSTGRES_ADMIN_DSN = "postgresql://fermplot:fermplot@localhost:5532/postgres"
TEST_DB_TEMPLATE = "postgresql+psycopg://fermplot:fermplot@localhost:5532/{db_name}"
UNIT_NORMALIZATION_REVISION = "f3a8c7e2d1b4"
PREVIOUS_REVISION = "a96d4ca3a8f1"


def _require_local_postgres() -> None:
    try:
        with psycopg.connect(POSTGRES_ADMIN_DSN, connect_timeout=2):
            return
    except psycopg.Error as exc:
        pytest.skip(f"Local Postgres not available for migration test: {exc}")


def _create_temp_database() -> str:
    _require_local_postgres()
    db_name = f"unit_normalization_{uuid4().hex}"
    with psycopg.connect(POSTGRES_ADMIN_DSN, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                psycopg.sql.SQL("CREATE DATABASE {}").format(
                    psycopg.sql.Identifier(db_name)
                )
            )
    return db_name


def _drop_temp_database(db_name: str) -> None:
    with psycopg.connect(POSTGRES_ADMIN_DSN, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT pg_terminate_backend(pid)
                FROM pg_stat_activity
                WHERE datname = %s AND pid <> pg_backend_pid()
                """,
                (db_name,),
            )
            cur.execute(
                psycopg.sql.SQL("DROP DATABASE IF EXISTS {}").format(
                    psycopg.sql.Identifier(db_name)
                )
            )


def _alembic_config(db_url: str) -> Config:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", db_url)
    return config


def test_unit_normalization_migration_upgrade_and_downgrade(
    monkeypatch: pytest.MonkeyPatch,
):
    """Should add conversion offsets and original normalized provenance cleanly."""
    db_name = _create_temp_database()
    db_url = TEST_DB_TEMPLATE.format(db_name=db_name)
    engine = create_engine(db_url)
    monkeypatch.setenv("DATABASE_URL", db_url)

    try:
        command.upgrade(_alembic_config(db_url), PREVIOUS_REVISION)
        command.upgrade(_alembic_config(db_url), UNIT_NORMALIZATION_REVISION)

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
        assert (
            "fk_measurements_normalized_original_unit_id_units"
            in normalized_foreign_keys
        )

        command.downgrade(_alembic_config(db_url), PREVIOUS_REVISION)

        downgraded_inspector = inspect(engine)
        downgraded_unit_columns = {
            column["name"] for column in downgraded_inspector.get_columns("units")
        }
        downgraded_normalized_columns = {
            column["name"]
            for column in downgraded_inspector.get_columns("measurements_normalized")
        }

        assert "conversion_offset" not in downgraded_unit_columns
        assert "original_value" not in downgraded_normalized_columns
        assert "original_unit_id" not in downgraded_normalized_columns
    finally:
        engine.dispose()
        monkeypatch.delenv("DATABASE_URL", raising=False)
        _drop_temp_database(db_name)
