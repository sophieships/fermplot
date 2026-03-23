"""Tests for identity models, migration, and principal schema."""

from pathlib import Path
from uuid import uuid4

import psycopg
import psycopg.sql
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from app.models.domain import ServicePrincipal, User
from app.schemas.auth import Principal

BACKEND_ROOT = Path(__file__).resolve().parents[1]
POSTGRES_ADMIN_DSN = "postgresql://fermplot:fermplot@localhost:5532/postgres"
TEST_DB_TEMPLATE = "postgresql+psycopg://fermplot:fermplot@localhost:5532/{db_name}"

def _require_local_postgres() -> None:
    try:
        with psycopg.connect(POSTGRES_ADMIN_DSN, connect_timeout=2):
            return
    except psycopg.Error as exc:
        pytest.skip(f"Local Postgres not available for migration test: {exc}")


def _create_temp_database() -> str:
    _require_local_postgres()
    db_name = f"identity_models_{uuid4().hex}"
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


def test_identity_migration_runs_cleanly(monkeypatch: pytest.MonkeyPatch):
    """Should apply the identity migration on a fresh database."""
    db_name = _create_temp_database()
    db_url = TEST_DB_TEMPLATE.format(db_name=db_name)
    engine = create_engine(db_url)
    monkeypatch.setenv("DATABASE_URL", db_url)

    try:
        command.upgrade(_alembic_config(db_url), "87e844d44a9f")

        inspector = inspect(engine)
        assert {
            "users", "roles", "user_roles",
            "service_principals", "service_principal_roles",
        }.issubset(set(inspector.get_table_names()))
    finally:
        engine.dispose()
        monkeypatch.delenv("DATABASE_URL", raising=False)
        _drop_temp_database(db_name)


def test_identity_roles_seeded(monkeypatch: pytest.MonkeyPatch):
    """Should seed the locked identity roles during migration."""
    db_name = _create_temp_database()
    db_url = TEST_DB_TEMPLATE.format(db_name=db_name)
    engine = create_engine(db_url)
    monkeypatch.setenv("DATABASE_URL", db_url)

    try:
        command.upgrade(_alembic_config(db_url), "87e844d44a9f")

        with engine.connect() as conn:
            roles = conn.execute(text("SELECT name FROM roles ORDER BY name")).scalars().all()

        assert roles == ["admin", "scientist", "technician", "viewer"]
    finally:
        engine.dispose()
        monkeypatch.delenv("DATABASE_URL", raising=False)
        _drop_temp_database(db_name)


def test_principal_schema_from_user_and_service_principal():
    """Should build a common principal response shape for both actor types."""
    user = User(
        id=uuid4(),
        email="scientist@example.com",
        display_name="Dr. Ada Scientist",
        is_active=True,
    )
    user_principal = Principal.from_user(user, ["scientist", "viewer"])

    service_principal = ServicePrincipal(
        id=uuid4(),
        name="Automation Worker",
        api_key_hash="a" * 64,
        is_active=True,
    )
    service_principal_model = Principal.from_service_principal(service_principal, ["admin"])

    assert user_principal.display_name == "Dr. Ada Scientist"
    assert user_principal.principal_type == "user"
    assert user_principal.roles == ["scientist", "viewer"]
    assert service_principal_model.display_name == "Automation Worker"
    assert service_principal_model.principal_type == "service"
    assert service_principal_model.roles == ["admin"]
