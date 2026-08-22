"""Tests for identity models, baseline construction, and principal schema."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, inspect, text

from app.models.domain import ServicePrincipal, User
from app.schemas.auth import Principal

@pytest.mark.integration
def test_identity_baseline_runs_cleanly(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    """Should apply the rolling baseline with identity tables."""
    db_url = guarded_database.migration_database_url
    engine = create_engine(db_url)
    monkeypatch.setenv("DATABASE_URL", db_url)

    try:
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
    """Should seed the locked identity roles during the rolling baseline."""
    db_url = guarded_database.migration_database_url
    engine = create_engine(db_url)
    monkeypatch.setenv("DATABASE_URL", db_url)

    try:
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


def test_user_password_hash_is_optional_and_never_leaves_via_principal():
    """Should model credentials as an optional column that no response schema exposes."""
    column = User.__table__.c.password_hash

    assert column.nullable is True
    assert column.type.length == 255

    user = User(
        id=uuid4(),
        email="scientist@example.com",
        display_name="Dr. Ada Scientist",
        is_active=True,
        password_hash="$argon2id$v=19$m=65536,t=3,p=4$stored",
    )
    principal = Principal.from_user(user, ["scientist"])

    assert "password_hash" not in Principal.model_fields
    assert "password_hash" not in principal.model_dump()
