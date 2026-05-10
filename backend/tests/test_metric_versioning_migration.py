"""Integration coverage for metric revision migration upgrade and downgrade."""

from pathlib import Path
from uuid import uuid4

import psycopg
import psycopg.sql
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

BACKEND_ROOT = Path(__file__).resolve().parents[1]
POSTGRES_ADMIN_DSN = "postgresql://fermplot:fermplot@localhost:5532/postgres"
TEST_DB_TEMPLATE = "postgresql+psycopg://fermplot:fermplot@localhost:5532/{db_name}"
METRIC_REVISION_REVISION = "a96d4ca3a8f1"
PREVIOUS_REVISION = "3df859b3ee6e"
CURATION_ACTION_REVISION = "5e31a2c4b8d9"
MEASUREMENT_LINEAGE_REVISION = "9c6a2f1d4e8b"


def _require_local_postgres() -> None:
    try:
        with psycopg.connect(POSTGRES_ADMIN_DSN, connect_timeout=2):
            return
    except psycopg.Error as exc:
        pytest.skip(f"Local Postgres not available for migration test: {exc}")


def _create_temp_database() -> str:
    _require_local_postgres()
    db_name = f"metric_versioning_{uuid4().hex}"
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


def test_metric_versioning_migration_upgrade_and_downgrade(
    monkeypatch: pytest.MonkeyPatch,
):
    """Should add metric revisions and remove them cleanly on downgrade."""
    db_name = _create_temp_database()
    db_url = TEST_DB_TEMPLATE.format(db_name=db_name)
    engine = create_engine(db_url)
    monkeypatch.setenv("DATABASE_URL", db_url)

    try:
        command.upgrade(_alembic_config(db_url), PREVIOUS_REVISION)

        with engine.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO measurement_types (id, code, name, data_type)
                    VALUES (:id, :code, :name, :data_type)
                    """
                ),
                {
                    "id": str(uuid4()),
                    "code": "test_metric",
                    "name": "Test Metric",
                    "data_type": "numeric",
                },
            )

        command.upgrade(_alembic_config(db_url), METRIC_REVISION_REVISION)

        inspector = inspect(engine)
        measurement_type_columns = {
            column["name"] for column in inspector.get_columns("measurement_types")
        }
        metric_revision_columns = {
            column["name"] for column in inspector.get_columns("metric_revisions")
        }
        metric_revision_constraints = {
            constraint["name"]
            for constraint in inspector.get_unique_constraints("metric_revisions")
        }

        assert "current_version" in measurement_type_columns
        assert {
            "id",
            "measurement_type_id",
            "version",
            "changed_by",
            "changed_at",
            "snapshot",
            "change_note",
        }.issubset(metric_revision_columns)
        assert "uq_metric_revisions_measurement_type_version" in metric_revision_constraints

        with engine.connect() as conn:
            versions = conn.execute(
                text("SELECT current_version FROM measurement_types WHERE code = :code"),
                {"code": "test_metric"},
            ).scalars().all()

        assert versions == [1]

        command.downgrade(_alembic_config(db_url), PREVIOUS_REVISION)

        downgraded_inspector = inspect(engine)
        downgraded_columns = {
            column["name"] for column in downgraded_inspector.get_columns("measurement_types")
        }
        assert "metric_revisions" not in downgraded_inspector.get_table_names()
        assert "current_version" not in downgraded_columns
    finally:
        engine.dispose()
        monkeypatch.delenv("DATABASE_URL", raising=False)
        _drop_temp_database(db_name)


def test_measurement_lineage_migration_upgrade_and_downgrade(
    monkeypatch: pytest.MonkeyPatch,
):
    """Should add nullable metric-version lineage columns and remove them cleanly."""
    db_name = _create_temp_database()
    db_url = TEST_DB_TEMPLATE.format(db_name=db_name)
    engine = create_engine(db_url)
    monkeypatch.setenv("DATABASE_URL", db_url)

    try:
        command.upgrade(_alembic_config(db_url), CURATION_ACTION_REVISION)
        command.upgrade(_alembic_config(db_url), MEASUREMENT_LINEAGE_REVISION)

        inspector = inspect(engine)
        normalized_columns = {
            column["name"]: column
            for column in inspector.get_columns("measurements_normalized")
        }
        curated_columns = {
            column["name"]: column
            for column in inspector.get_columns("measurements")
        }

        assert "measurement_type_version" in normalized_columns
        assert "measurement_type_version" in curated_columns
        assert normalized_columns["measurement_type_version"]["nullable"] is True
        assert curated_columns["measurement_type_version"]["nullable"] is True

        command.downgrade(_alembic_config(db_url), CURATION_ACTION_REVISION)

        downgraded_inspector = inspect(engine)
        downgraded_normalized_columns = {
            column["name"]
            for column in downgraded_inspector.get_columns("measurements_normalized")
        }
        downgraded_curated_columns = {
            column["name"] for column in downgraded_inspector.get_columns("measurements")
        }
        assert "measurement_type_version" not in downgraded_normalized_columns
        assert "measurement_type_version" not in downgraded_curated_columns
    finally:
        engine.dispose()
        monkeypatch.delenv("DATABASE_URL", raising=False)
        _drop_temp_database(db_name)
