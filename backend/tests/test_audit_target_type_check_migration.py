"""Integration coverage for the audit_logs.target_type CHECK constraint migration."""

from pathlib import Path
from uuid import uuid4

import psycopg
import psycopg.sql
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

BACKEND_ROOT = Path(__file__).resolve().parents[1]
POSTGRES_ADMIN_DSN = "postgresql://fermplot:fermplot@localhost:5532/postgres"
TEST_DB_TEMPLATE = "postgresql+psycopg://fermplot:fermplot@localhost:5532/{db_name}"
CONSTRAINT_NAME = "audit_logs_target_type_check"

# Partition-covered event_time keeps INSERTs deterministic regardless of server clock.
VALID_EVENT_TIME = "2026-06-15 00:00:00+00"


def _require_local_postgres() -> None:
    try:
        with psycopg.connect(POSTGRES_ADMIN_DSN, connect_timeout=2):
            return
    except psycopg.Error as exc:
        pytest.skip(f"Local Postgres not available for migration test: {exc}")


def _create_temp_database() -> str:
    _require_local_postgres()
    db_name = f"audit_target_type_{uuid4().hex}"
    with psycopg.connect(POSTGRES_ADMIN_DSN, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                psycopg.sql.SQL("CREATE DATABASE {}").format(psycopg.sql.Identifier(db_name))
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


def _constraint_names(engine, table_name: str) -> set[str]:
    with engine.connect() as conn:
        return set(
            conn.execute(
                text(
                    """
                    SELECT conname
                    FROM pg_constraint
                    WHERE conrelid = to_regclass(:table_name)
                    """
                ),
                {"table_name": table_name},
            ).scalars()
        )


def _insert_audit_log(engine, target_type: str) -> None:
    """Stage one audit row; prev_hash/row_hash are filled by the DB trigger."""
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO audit_logs (event_time, actor, action, target_type, target_id)
                VALUES (:event_time, :actor, :action, :target_type, :target_id)
                """
            ),
            {
                "event_time": VALID_EVENT_TIME,
                "actor": "migration-test",
                "action": "create",
                "target_type": target_type,
                "target_id": str(uuid4()),
            },
        )


def test_audit_target_type_check_constraint_enforced(monkeypatch: pytest.MonkeyPatch):
    """Should reject out-of-enum target_type values and accept valid ones."""
    db_name = _create_temp_database()
    db_url = TEST_DB_TEMPLATE.format(db_name=db_name)
    engine = create_engine(db_url)
    monkeypatch.setenv("DATABASE_URL", db_url)

    try:
        command.upgrade(_alembic_config(db_url), "head")

        assert CONSTRAINT_NAME in _constraint_names(engine, "audit_logs")

        # A valid enum value is accepted.
        _insert_audit_log(engine, "run")

        # Out-of-enum values are rejected by the CHECK constraint. Empty string is a
        # distinct bad value that passes the NOT NULL guard, so it must be caught here.
        for invalid in ("not_a_real_target_type", ""):
            with pytest.raises(IntegrityError) as exc_info:
                _insert_audit_log(engine, invalid)
            assert CONSTRAINT_NAME in str(exc_info.value)

        # Downgrade removes the constraint, restoring the prior (unconstrained) shape.
        command.downgrade(_alembic_config(db_url), "0003_derived_metrics")
        assert CONSTRAINT_NAME not in _constraint_names(engine, "audit_logs")

        # With the constraint gone, the previously-rejected value now inserts.
        _insert_audit_log(engine, "not_a_real_target_type")
    finally:
        engine.dispose()
        monkeypatch.delenv("DATABASE_URL", raising=False)
        _drop_temp_database(db_name)


def test_audit_target_type_check_accepts_offline_assay_targets(monkeypatch: pytest.MonkeyPatch):
    """Should accept the sample and assay_result targets added by migration 0005."""
    db_name = _create_temp_database()
    db_url = TEST_DB_TEMPLATE.format(db_name=db_name)
    engine = create_engine(db_url)
    monkeypatch.setenv("DATABASE_URL", db_url)

    try:
        command.upgrade(_alembic_config(db_url), "head")

        assert CONSTRAINT_NAME in _constraint_names(engine, "audit_logs")

        # The offline-assay targets added in 0005 are accepted.
        _insert_audit_log(engine, "sample")
        _insert_audit_log(engine, "assay_result")

        # An out-of-enum value is still rejected by the widened constraint.
        with pytest.raises(IntegrityError) as exc_info:
            _insert_audit_log(engine, "not_a_real_target_type")
        assert CONSTRAINT_NAME in str(exc_info.value)
    finally:
        engine.dispose()
        monkeypatch.delenv("DATABASE_URL", raising=False)
        _drop_temp_database(db_name)
