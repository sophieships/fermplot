"""MCP environment configuration, delegated secrets and standalone imports."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from app.mcp.settings import (
    API_ORIGIN,
    API_TOKEN,
    APP_ORIGIN,
    WORKSPACE_ID,
    AdapterConfigurationError,
    AdapterSettings,
    DelegatedCredential,
)
from tests.mcp_adapter_fixtures import BACKEND, BOARD_ID, ENVIRONMENT, SECRET, WORKSPACE, _settings


def test_settings_require_a_delegated_secret_and_bare_origins():
    settings = _settings()

    assert settings.api_origin == "https://api.example.test"
    assert settings.app_origin == "https://app.example.test"
    assert settings.workspace_id == WORKSPACE
    assert settings.board_link(BOARD_ID) == f"https://app.example.test/boards/{BOARD_ID}"
    assert _settings(**{APP_ORIGIN: ""}).app_origin == "https://api.example.test"

    for token in ("eyJhbGciOiJIUzI1NiJ9.session.jwt", "fermplot_access=abc", "fp_short", ""):
        with pytest.raises(AdapterConfigurationError, match=API_TOKEN):
            DelegatedCredential.from_environment({**ENVIRONMENT, API_TOKEN: token})
    for origin in ("api.example.test", "https://api.example.test/api", "https://u:p@api.test"):
        with pytest.raises(AdapterConfigurationError, match=API_ORIGIN):
            _settings(**{API_ORIGIN: origin})
    with pytest.raises(AdapterConfigurationError, match=WORKSPACE_ID):
        _settings(**{WORKSPACE_ID: "not-a-uuid"})
    with pytest.raises(AdapterConfigurationError, match=f"missing environment: {API_ORIGIN}"):
        AdapterSettings.from_environment({API_TOKEN: SECRET, WORKSPACE_ID: str(WORKSPACE)})


def test_the_credential_leaves_the_environment_and_never_appears_in_a_repr():
    environ = dict(ENVIRONMENT)

    credential = DelegatedCredential.from_environment(environ)

    assert API_TOKEN not in environ
    assert credential.usable is True
    assert credential.authorization() == f"Bearer {SECRET}"
    assert SECRET not in repr(credential)
    assert SECRET not in repr(_settings())


def test_the_adapter_imports_without_a_database_url():
    completed = subprocess.run(
        [sys.executable, "-c", "import app.mcp.tools, app.mcp.guide; print('ok')"],
        cwd=BACKEND,
        env={key: value for key, value in os.environ.items() if key != "DATABASE_URL"},
        capture_output=True,
        check=False,
        text=True,
    )

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "ok"


@pytest.mark.core
@pytest.mark.parametrize("userinfo", ["@", ":@"])
def test_the_adapter_refuses_empty_userinfo_on_startup(userinfo: str):
    completed = subprocess.run(
        [sys.executable, "-m", "app.mcp"],
        cwd=BACKEND,
        env={**os.environ, **ENVIRONMENT, API_ORIGIN: f"https://{userinfo}api.example.test"},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
        text=True,
        timeout=15,
    )

    assert completed.returncode == 2, completed.stderr
    assert completed.stderr.strip() == (
        "fermplot mcp: FERMPLOT_API_ORIGIN must be an http(s) origin with no path, query or credentials"
    )
