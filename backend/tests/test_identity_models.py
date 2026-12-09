"""Tests for the principal schema built from identity models."""

from uuid import uuid4

from app.models.domain import User
from app.schemas.auth import Principal


def test_principal_schema_from_user():
    user = User(
        id=uuid4(),
        email="scientist@example.com",
        display_name="Dr. Ada Scientist",
        is_active=True,
    )
    user_principal = Principal.from_user(user, ["scientist", "viewer"])

    assert user_principal.display_name == "Dr. Ada Scientist"
    assert user_principal.principal_type == "user"
    assert user_principal.roles == ["scientist", "viewer"]
