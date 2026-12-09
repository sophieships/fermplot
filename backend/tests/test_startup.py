"""Tests for the configuration the application refuses at startup."""

from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.main import app


def test_application_startup_refuses_an_unknown_auth_mode(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AUTH_MODE", "typo")

    with pytest.raises(RuntimeError, match="AUTH_MODE='typo'"):
        with TestClient(app):
            pass


def test_application_startup_refuses_disabled_auth_in_production(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("ENV", "production")

    with pytest.raises(RuntimeError, match="AUTH_MODE=disabled"):
        with TestClient(app):
            pass


@pytest.mark.parametrize(
    ("auth_mode", "env"),
    [("jwt", "production"), ("disabled", "development")],
)
def test_application_starts_and_reports_healthy_with_a_valid_auth_mode(
    monkeypatch: pytest.MonkeyPatch, api_client, auth_mode: str, env: str
):
    monkeypatch.setenv("AUTH_MODE", auth_mode)
    monkeypatch.setenv("ENV", env)

    client = api_client(db=MagicMock())

    assert client.get("/health").status_code == 200


@pytest.mark.parametrize(
    "environment,expected",
    [
        ({}, "JWT_SECRET"),
        (
            {"JWT_SECRET": "startup-test-secret-of-enough-length", "JWT_ACCESS_TTL_SECONDS": "15m"},
            "JWT_ACCESS_TTL_SECONDS",
        ),
    ],
)
def test_default_mode_refuses_unusable_token_configuration(monkeypatch, environment, expected):
    monkeypatch.delenv("AUTH_MODE", raising=False)
    monkeypatch.delenv("JWT_SECRET", raising=False)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(RuntimeError, match=expected):
        with TestClient(app):
            pass
