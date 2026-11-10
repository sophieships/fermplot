"""Tests for the ingestion worker's engine and process wiring."""

import importlib
import sys
import threading
from contextlib import contextmanager

import pytest
import sqlalchemy

from app.api.endpoints.upload import MAX_FILE_SIZE
from app.workers import __main__ as worker_main
from app.workers.engine import (
    WORKER_APPLICATION_NAME,
    WORKER_IDLE_IN_TRANSACTION_TIMEOUT_MS,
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
    assert (
        WORKER_IDLE_IN_TRANSACTION_TIMEOUT_MS
        >= megabytes * _PESSIMISTIC_PARSE_MS_PER_MB
    )


def test_main_runs_the_worker_on_the_worker_engine(monkeypatch: pytest.MonkeyPatch):
    class _StubEngine:
        def __init__(self):
            self.disposed = False

        def dispose(self):
            self.disposed = True

    fake_engine = _StubEngine()
    built: dict[str, object] = {}

    class _StubWorker:
        def __init__(self, db, *, lease_seconds, heartbeat_session_factory):
            built["db"] = db
            built["lease_seconds"] = lease_seconds
            built["heartbeat_session_factory"] = heartbeat_session_factory

        def run_until_stopped(self, should_stop, *, poll_seconds, actor):
            assert should_stop() is False
            assert should_stop() is False
            built["poll_seconds"] = poll_seconds
            built["actor"] = actor

    class _StubSession:
        def __init__(self):
            self.closed = False

        def close(self):
            self.closed = True

    sessions: list[_StubSession] = []

    def fake_sessionmaker(*, autocommit, autoflush, bind):
        built["bind"] = bind
        built["autocommit"] = autocommit
        built["autoflush"] = autoflush

        def factory():
            session = _StubSession()
            sessions.append(session)
            return session

        return factory

    monkeypatch.setattr(worker_main, "create_worker_engine", lambda: fake_engine)
    monkeypatch.setattr(worker_main, "sessionmaker", fake_sessionmaker)
    monkeypatch.setattr(worker_main, "IngestionWorker", _StubWorker)
    monkeypatch.setattr(worker_main, "start_job_threads", lambda stopping: ([], []))
    purges_stopped: list[bool] = []

    def _stub_purge(session_factory, stopping, *, interval_seconds):
        purges_stopped.append(stopping.wait(5))

    monkeypatch.setattr(worker_main, "purge_sessions_until_stopped", _stub_purge)
    sweeps: list[tuple[object, bool]] = []

    def _stub_sweep(bind, stopping, **_settings):
        sweeps.append((bind, stopping.wait(5)))

    monkeypatch.setattr(worker_main.reservation_sweep, "run_until_stopped", _stub_sweep)
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)

    assert worker_main.main() == 0
    assert fake_engine.disposed is True
    assert built["bind"] is fake_engine
    assert built["autocommit"] is False
    assert built["db"] is sessions[0]
    assert built["db"].closed is True
    assert built["heartbeat_session_factory"]() is sessions[1]
    assert built["actor"] == "ingestion-worker"
    assert purges_stopped == [True]
    assert sweeps == [(fake_engine, True)]
    sessions[1].close()
