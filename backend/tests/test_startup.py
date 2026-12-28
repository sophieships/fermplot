"""Tests for the configuration the application refuses at startup."""

from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.workers import __main__ as workers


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


@pytest.mark.parametrize("env", ["production", None, "staging"])
def test_application_startup_refuses_non_strict_audit_outside_development(
    monkeypatch: pytest.MonkeyPatch, env: str | None
):
    if env is None:
        monkeypatch.delenv("ENV", raising=False)
    else:
        monkeypatch.setenv("ENV", env)
    monkeypatch.setenv("AUDIT_STRICT", "false")

    with pytest.raises(
        RuntimeError,
        match="AUDIT_STRICT=false only allowed when ENV=development",
    ):
        with TestClient(app):
            pass


def test_application_starts_with_non_strict_audit_in_development(
    monkeypatch: pytest.MonkeyPatch, api_client
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUDIT_STRICT", "false")

    client = api_client(db=MagicMock())

    assert client.get("/health").status_code == 200


@pytest.mark.parametrize("env", ["production", None])
def test_worker_startup_refuses_non_strict_audit_outside_development(
    monkeypatch: pytest.MonkeyPatch, env: str | None
):
    engine = MagicMock()
    monkeypatch.setattr(workers.threading, "excepthook", workers.threading.excepthook)
    monkeypatch.setattr(workers.signal, "signal", MagicMock())
    monkeypatch.setattr(workers, "create_worker_engine", engine)
    if env is None:
        monkeypatch.delenv("ENV", raising=False)
    else:
        monkeypatch.setenv("ENV", env)
    monkeypatch.setenv("AUDIT_STRICT", "false")

    with pytest.raises(
        RuntimeError,
        match="AUDIT_STRICT=false only allowed when ENV=development",
    ):
        workers.main()
    assert not engine.called
