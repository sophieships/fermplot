import importlib
import sys
from contextlib import contextmanager

import pytest
import sqlalchemy

MODULE_NAME = "app.db.database"
TEST_DATABASE_URL = "postgresql+psycopg://test:test@localhost:5532/test"


@contextmanager
def load_database_module(monkeypatch: pytest.MonkeyPatch, **env_vars: str):
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    for key in ("POOL_SIZE", "POOL_MAX_OVERFLOW", "POOL_TIMEOUT"):
        monkeypatch.delenv(key, raising=False)
    for key, value in env_vars.items():
        monkeypatch.setenv(key, value)

    captured: dict[str, object] = {}
    fake_engine = object()
    original_module = sys.modules.get(MODULE_NAME)
    original_package = sys.modules.get("app.db")

    def fake_create_engine(url: str, **kwargs: object) -> object:
        captured["url"] = url
        captured["kwargs"] = kwargs
        return fake_engine

    monkeypatch.setattr(sqlalchemy, "create_engine", fake_create_engine)
    try:
        sys.modules.pop(MODULE_NAME, None)
        module = importlib.import_module(MODULE_NAME)
        yield module, fake_engine, captured
    finally:
        sys.modules.pop(MODULE_NAME, None)
        if original_module is not None:
            sys.modules[MODULE_NAME] = original_module
        if original_package is not None:
            if original_module is not None:
                original_package.database = original_module
            elif hasattr(original_package, "database"):
                delattr(original_package, "database")


@pytest.mark.parametrize(
    ("env_vars", "expected_pool"),
    [
        pytest.param({}, (10, 20, 30), id="defaults"),
        pytest.param(
            {"POOL_SIZE": "15", "POOL_MAX_OVERFLOW": "25", "POOL_TIMEOUT": "45"},
            (15, 25, 45),
            id="env-overrides",
        ),
    ],
)
def test_engine_pool_configuration(
    monkeypatch: pytest.MonkeyPatch,
    env_vars: dict[str, str],
    expected_pool: tuple[int, int, int],
):
    pool_size, max_overflow, pool_timeout = expected_pool

    with load_database_module(monkeypatch, **env_vars) as (module, fake_engine, captured):
        assert module.engine is fake_engine
        assert captured["url"] == TEST_DATABASE_URL
        settings = captured["kwargs"]
        assert settings["pool_size"] == pool_size
        assert settings["max_overflow"] == max_overflow
        assert settings["pool_timeout"] == pool_timeout
        assert settings["pool_pre_ping"] is True
        assert settings["hide_parameters"] is True


def test_the_engine_keeps_bound_parameters_out_of_error_text():
    """A DBAPI error must not put the bound `password_hash` (a cracking target) in the log."""
    from app.db.database import engine

    assert engine.hide_parameters is True
