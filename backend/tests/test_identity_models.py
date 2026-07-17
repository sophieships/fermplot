"""Tests for identity models, migration, and principal schema."""

from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from app.models.domain import ServicePrincipal, User
from app.schemas.auth import Principal

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def _alembic_config(db_url: str) -> Config:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", db_url)
    return config


@pytest.mark.integration
def test_identity_baseline_runs_cleanly(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    """Should apply the v0.1 baseline with identity tables."""
    db_url = guarded_database.migration_database_url
    engine = create_engine(db_url)
    monkeypatch.setenv("DATABASE_URL", db_url)

    try:
        command.downgrade(_alembic_config(db_url), "base")
        command.upgrade(_alembic_config(db_url), "head")

        inspector = inspect(engine)
        assert {
            "users",
            "roles",
            "user_roles",
            "service_principals",
            "service_principal_roles",
        }.issubset(set(inspector.get_table_names()))
    finally:
        engine.dispose()
        monkeypatch.delenv("DATABASE_URL", raising=False)


@pytest.mark.integration
def test_identity_roles_seeded_by_baseline(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    """Should seed the locked identity roles during the v0.1 baseline."""
    db_url = guarded_database.migration_database_url
    engine = create_engine(db_url)
    monkeypatch.setenv("DATABASE_URL", db_url)

    try:
        command.downgrade(_alembic_config(db_url), "base")
        command.upgrade(_alembic_config(db_url), "head")

        with engine.connect() as conn:
            roles = conn.execute(text("SELECT name FROM roles ORDER BY name")).scalars().all()

        assert roles == ["admin", "scientist", "technician", "viewer"]
    finally:
        engine.dispose()
        monkeypatch.delenv("DATABASE_URL", raising=False)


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
