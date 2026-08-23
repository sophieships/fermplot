from contextlib import contextmanager
import importlib
import sys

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
                setattr(original_package, "database", original_module)
            elif hasattr(original_package, "database"):
                delattr(original_package, "database")


def test_engine_uses_default_pool_configuration(monkeypatch: pytest.MonkeyPatch):
    with load_database_module(monkeypatch) as (module, fake_engine, captured):
        assert module.engine is fake_engine
        assert captured == {
            "url": TEST_DATABASE_URL,
            "kwargs": {
                "pool_size": 10,
                "max_overflow": 20,
                "pool_timeout": 30,
                "pool_pre_ping": True,
                "hide_parameters": True,
            },
        }


def test_engine_uses_env_override_pool_configuration(monkeypatch: pytest.MonkeyPatch):
    with load_database_module(
        monkeypatch,
        POOL_SIZE="15",
        POOL_MAX_OVERFLOW="25",
        POOL_TIMEOUT="45",
    ) as (module, fake_engine, captured):
        assert module.engine is fake_engine
        assert captured == {
            "url": TEST_DATABASE_URL,
            "kwargs": {
                "pool_size": 15,
                "max_overflow": 25,
                "pool_timeout": 45,
                "pool_pre_ping": True,
                "hide_parameters": True,
            },
        }


def test_the_engine_keeps_bound_parameters_out_of_error_text():
    """Should not render bound values into a database error.

    `users.password_hash` is a bound parameter on every account write, so an
    unhandled DBAPI error would otherwise put an Argon2 hash — an
    offline-cracking target — into the log alongside the traceback.
    """
    from app.db.database import engine

    assert engine.hide_parameters is True
