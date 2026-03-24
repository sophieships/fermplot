"""Integration test coverage for the metric qualifier migration."""

from pathlib import Path
from uuid import uuid4

import psycopg
import psycopg.sql
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

BACKEND_ROOT = Path(__file__).resolve().parents[1]
POSTGRES_ADMIN_DSN = "postgresql://fermplot:fermplot@localhost:5532/postgres"
TEST_DB_TEMPLATE = "postgresql+psycopg://fermplot:fermplot@localhost:5532/{db_name}"
QUALIFIER_REVISION = "6f1f0b739f7b"
QUALIFIER_DOWN_REVISION = "3df859b3ee6e"
QUALIFIER_COLUMNS = {"method", "basis", "wavelength", "assay_type"}


def _require_local_postgres() -> None:
    try:
        with psycopg.connect(POSTGRES_ADMIN_DSN, connect_timeout=2):
            return
    except psycopg.Error as exc:
        pytest.skip(f"Local Postgres not available for migration test: {exc}")


def _create_temp_database() -> str:
    _require_local_postgres()
    db_name = f"metric_qualifiers_{uuid4().hex}"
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


def test_metric_qualifier_migration_upgrade_and_downgrade(
    monkeypatch: pytest.MonkeyPatch,
):
    """Should add and remove the qualifier columns cleanly."""
    db_name = _create_temp_database()
    db_url = TEST_DB_TEMPLATE.format(db_name=db_name)
    engine = create_engine(db_url)
    monkeypatch.setenv("DATABASE_URL", db_url)

    try:
        command.upgrade(_alembic_config(db_url), QUALIFIER_DOWN_REVISION)
        assert QUALIFIER_COLUMNS.isdisjoint(_measurement_type_columns(engine))

        command.upgrade(_alembic_config(db_url), QUALIFIER_REVISION)
        assert QUALIFIER_COLUMNS.issubset(_measurement_type_columns(engine))

        command.downgrade(_alembic_config(db_url), QUALIFIER_DOWN_REVISION)
        assert QUALIFIER_COLUMNS.isdisjoint(_measurement_type_columns(engine))
    finally:
        engine.dispose()
        monkeypatch.delenv("DATABASE_URL", raising=False)
        _drop_temp_database(db_name)
