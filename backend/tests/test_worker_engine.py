"""Tests for the worker's engine and process wiring."""

import importlib
import sys
import threading
from contextlib import contextmanager

import pytest
import sqlalchemy
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.api.endpoints.upload import MAX_FILE_SIZE
from app.workers import __main__ as worker_main
from app.workers.engine import (
    WORKER_APPLICATION_NAME,
    WORKER_IDLE_IN_TRANSACTION_TIMEOUT_MS,
    WORKER_STATEMENT_TIMEOUT_MS,
    create_worker_engine,
    worker_session_options,
)

WORKER_DATABASE_URL = "postgresql+psycopg://test:test@localhost:5532/test"

# A pure-Python parse holds the science transaction idle for its whole duration.
# One second per megabyte is far slower than any real parse, so a ceiling below
# this would kill a legitimate upload rather than bound a leaked snapshot.
_PESSIMISTIC_PARSE_MS_PER_MB = 1_000


@contextmanager
def _reloaded_worker_engine(monkeypatch: pytest.MonkeyPatch, **env: str):
    """Import the worker engine afresh under a given pool environment."""
    monkeypatch.setenv("DATABASE_URL", WORKER_DATABASE_URL)
    for key in ("POOL_SIZE", "POOL_MAX_OVERFLOW", "POOL_TIMEOUT"):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)

    captured: dict[str, object] = {}
    fake_engine = object()

    def fake_create_engine(url: str, **kwargs: object) -> object:
        captured["url"] = url
        captured["kwargs"] = kwargs
        return fake_engine

    monkeypatch.setattr(sqlalchemy, "create_engine", fake_create_engine)
    saved = {name: sys.modules.get(name) for name in ("app.db.database", "app.workers.engine")}
    try:
        for name in saved:
            sys.modules.pop(name, None)
        module = importlib.import_module("app.workers.engine")
        yield module, fake_engine, captured
    finally:
        for name, original in saved.items():
            if original is not None:
                sys.modules[name] = original
            else:
                sys.modules.pop(name, None)


def test_worker_engine_reads_the_pool_environment(monkeypatch: pytest.MonkeyPatch):
    with _reloaded_worker_engine(
        monkeypatch,
        POOL_SIZE="3",
        POOL_MAX_OVERFLOW="4",
        POOL_TIMEOUT="7",
    ) as (module, fake_engine, captured):
        assert module.create_worker_engine(WORKER_DATABASE_URL) is fake_engine
        assert captured == {
            "url": WORKER_DATABASE_URL,
            "kwargs": {
                "pool_size": 3,
                "max_overflow": 4,
                "pool_timeout": 7,
                "pool_pre_ping": True,
                "hide_parameters": True,
                "connect_args": {
                    "options": worker_session_options(),
                    "application_name": WORKER_APPLICATION_NAME,
                },
            },
        }


def test_worker_engine_defaults_without_pool_environment(monkeypatch: pytest.MonkeyPatch):
    with _reloaded_worker_engine(monkeypatch) as (module, _, captured):
        module.create_worker_engine()
        assert captured["url"] == WORKER_DATABASE_URL
        assert captured["kwargs"]["pool_size"] == 10
        assert captured["kwargs"]["max_overflow"] == 20


def test_idle_timeout_clears_a_full_size_parse():
    megabytes = MAX_FILE_SIZE / (1024 * 1024)
    assert WORKER_IDLE_IN_TRANSACTION_TIMEOUT_MS >= megabytes * _PESSIMISTIC_PARSE_MS_PER_MB


def test_main_runs_the_purge_the_sweep_and_the_job_threads_until_stopped(
    monkeypatch: pytest.MonkeyPatch,
):
    class _StubEngine:
        def __init__(self):
            self.disposed = False

        def dispose(self):
            self.disposed = True

    fake_engine, job_engine = _StubEngine(), _StubEngine()
    built: dict[str, object] = {}

    def fake_sessionmaker(*, autocommit, autoflush, bind):
        built.update(bind=bind, autocommit=autocommit, autoflush=autoflush)
        return "worker-sessions"

    def fake_start_job_threads(stopping, *, recompute_engine):
        assert recompute_engine is fake_engine
        stopping.set()
        return [], [job_engine]

    monkeypatch.setattr(worker_main, "create_worker_engine", lambda: fake_engine)
    monkeypatch.setattr(worker_main, "sessionmaker", fake_sessionmaker)
    monkeypatch.setattr(worker_main, "start_job_threads", fake_start_job_threads)
    purges: list[tuple[object, bool]] = []

    def _stub_purge(session_factory, stopping, *, interval_seconds):
        purges.append((session_factory, stopping.wait(5)))

    monkeypatch.setattr(worker_main, "purge_sessions_until_stopped", _stub_purge)
    sweeps: list[tuple[object, bool]] = []

    def _stub_sweep(bind, stopping, **_settings):
        sweeps.append((bind, stopping.wait(5)))

    monkeypatch.setattr(worker_main.reservation_sweep, "run_until_stopped", _stub_sweep)
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)

    assert worker_main.main() == 0
    assert (fake_engine.disposed, job_engine.disposed) == (True, True)
    assert built == {"bind": fake_engine, "autocommit": False, "autoflush": False}
    assert purges == [("worker-sessions", True)]
    assert sweeps == [(fake_engine, True)]


@pytest.mark.integration
def test_worker_sessions_carry_the_role_timeouts(guarded_database) -> None:
    engine = create_worker_engine(guarded_database.database_url)
    settings = text("SELECT name, setting FROM pg_settings WHERE name = ANY(:names) ORDER BY name")
    names = ["idle_in_transaction_session_timeout", "lock_timeout", "statement_timeout"]
    try:
        with Session(engine) as db:
            worker_values = {
                name: setting for name, setting in db.execute(settings, {"names": names})
            }
    finally:
        engine.dispose()

    api_engine = create_engine(guarded_database.database_url)
    try:
        with Session(api_engine) as db:
            api_values = {name: setting for name, setting in db.execute(settings, {"names": names})}
    finally:
        api_engine.dispose()

    assert worker_values["idle_in_transaction_session_timeout"] == str(
        WORKER_IDLE_IN_TRANSACTION_TIMEOUT_MS
    )
    assert worker_values["statement_timeout"] == str(WORKER_STATEMENT_TIMEOUT_MS)
    # The heartbeat and the pipeline both wait on real locks and share this engine,
    # so a lock_timeout here would fail those waits instead of bounding them.
    assert worker_values["lock_timeout"] == api_values["lock_timeout"]
    assert api_values["idle_in_transaction_session_timeout"] != str(
        WORKER_IDLE_IN_TRANSACTION_TIMEOUT_MS
    )
    assert api_values["statement_timeout"] != str(WORKER_STATEMENT_TIMEOUT_MS)
