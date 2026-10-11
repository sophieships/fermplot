"""Tests for the principal schema built from identity models."""

from uuid import uuid4

from app.models.domain import ServicePrincipal, User
from app.schemas.auth import Principal

def test_principal_schema_from_user_and_service_principal():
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
    user = User(
        id=uuid4(),
        email="scientist@example.com",
        display_name="Dr. Ada Scientist",
        is_active=True,
        password_hash="$argon2id$v=19$m=65536,t=3,p=4$stored",
    )
    principal = Principal.from_user(user, ["scientist"])

    assert "password_hash" not in principal.model_dump()
