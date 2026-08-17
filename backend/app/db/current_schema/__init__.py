"""Canonical PostgreSQL-only objects for the rolling current schema."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import Connection, Table

from app.models.base import Base
import app.models.settings  # noqa: F401
from app.models.domain import AuditLog

_RESOURCE_ROOT = Path(__file__).resolve().parent


def current_schema_model_tables() -> list[Table]:
    """Return model-owned tables, excluding the partitioned audit relation."""
    return [table for table in Base.metadata.sorted_tables if table is not AuditLog.__table__]


def prepare_current_postgres_objects(connection: Connection) -> None:
    """Install extensions and functions required while model tables are created."""
    connection.exec_driver_sql(
        'CREATE EXTENSION IF NOT EXISTS pgcrypto WITH SCHEMA public; '
        'CREATE EXTENSION IF NOT EXISTS "uuid-ossp" WITH SCHEMA public;'
    )
    _execute_resource(connection, "functions.sql")


def install_current_postgres_objects(connection: Connection) -> None:
    """Install final partitioning, triggers, and column-list foreign keys."""
    _execute_resource(connection, "audit_schema.sql")
    _execute_resource(connection, "column_list_foreign_keys.sql")
    _execute_resource(connection, "triggers.sql")


def seed_current_structural_rows(connection: Connection) -> None:
    """Insert rows required before mutable catalog and development seed runners."""
    _execute_resource(connection, "structural_seed.sql")


def create_current_schema(connection: Connection) -> None:
    """Create the complete fresh current schema on one empty PostgreSQL database."""
    prepare_current_postgres_objects(connection)
    Base.metadata.create_all(connection, tables=current_schema_model_tables())
    install_current_postgres_objects(connection)
    seed_current_structural_rows(connection)


def _execute_resource(connection: Connection, name: str) -> None:
    sql = (_RESOURCE_ROOT / name).read_text()
    connection.exec_driver_sql(sql.replace("%", "%%"))
