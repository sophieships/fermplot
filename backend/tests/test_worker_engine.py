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


@pytest.mark.parametrize("unexpected_exit", [False, True])
def test_main_runs_the_worker_on_the_worker_engine(monkeypatch: pytest.MonkeyPatch, caplog, unexpected_exit):
    class _StubEngine:
        def __init__(self):
            self.disposed = False

        def dispose(self):
            self.disposed = True

    fake_engine = _StubEngine()
    built: dict[str, object] = {}
    screening_started = threading.Event()
    screening_finished = threading.Event()
    original_join = threading.Thread.join

    class _ObservedThread(threading.Thread):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            built["thread"] = self

        def join(self, *args, **kwargs):
            assert built["stopping"].is_set()
            super().join(*args, **kwargs)
            built["joined"] = True

    class _StubWorker:
        def __init__(self, db, *, lease_seconds, heartbeat_session_factory):
            built["db"] = db
            built["lease_seconds"] = lease_seconds
            built["heartbeat_session_factory"] = heartbeat_session_factory

        def run_until_stopped(self, should_stop, *, poll_seconds, actor):
            assert screening_started.wait(5)
            if unexpected_exit:
                original_join(built["thread"], timeout=5)
                assert not built["thread"].is_alive()
            else:
                assert not screening_finished.is_set()
            assert should_stop() is False
            assert should_stop() is False
            built["poll_seconds"] = poll_seconds
            built["actor"] = actor

    class _StubSession:
        def __init__(self):
            self.closed = False

        def close(self):
            if self is built["screening_db"]:
                assert built["joined"] is True
                assert screening_finished.is_set()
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
    class _StubScreeningWorker:
        def __init__(self, db):
            built["screening_db"] = db

        def run_until_stopped(self, stopping, *, poll_seconds):
            built["screening_poll_seconds"] = poll_seconds
            built["stopping"] = stopping
            screening_started.set()
            if not unexpected_exit:
                assert stopping.wait(5)
                assert not built["screening_db"].closed
            screening_finished.set()

    monkeypatch.setattr(worker_main, "IngestionWorker", _StubWorker)
    monkeypatch.setattr(worker_main, "ScreeningImportWorker", _StubScreeningWorker)
    monkeypatch.setattr(worker_main.threading, "Thread", _ObservedThread)

    assert worker_main.main() == 0
    assert fake_engine.disposed is True
    assert built["bind"] is fake_engine
    assert built["autocommit"] is False
    assert built["db"] is sessions[0]
    assert built["db"].closed is True
    assert built["screening_db"] is sessions[1]
    assert sessions[1].closed is True
    assert built["screening_poll_seconds"] == built["poll_seconds"]
    assert built["heartbeat_session_factory"]() is sessions[2]
    assert built["actor"] == "ingestion-worker"
    errors = [record.message for record in caplog.records if record.levelname == "ERROR"]
    assert errors == (["Screening import worker stopped unexpectedly"] if unexpected_exit else [])


@pytest.mark.parametrize("enabled", [False, True])
def test_screening_runner_idles_until_its_capability_is_enabled(monkeypatch, enabled):
    from unittest.mock import Mock
    from app.workers import screening

    worker = screening.ScreeningImportWorker.__new__(screening.ScreeningImportWorker)
    stopping = Mock()
    stopping.is_set.side_effect = [False, True]
    worker.reap_expired_leases = Mock(return_value=0)
    worker.run_once = Mock(return_value=None)
    monkeypatch.setattr(screening, "configured_capabilities", lambda: {"screening": enabled})
    worker.run_until_stopped(stopping, poll_seconds=2)
    assert worker.reap_expired_leases.call_count == int(enabled)
    assert worker.run_once.call_count == int(enabled)
    stopping.wait.assert_called_once_with(2)


def test_screening_runner_retries_configuration_read_failures(monkeypatch, caplog):
    from unittest.mock import Mock, call
    from app.workers import screening

    worker = screening.ScreeningImportWorker.__new__(screening.ScreeningImportWorker)
    worker._db = Mock()
    worker.reap_expired_leases = Mock(return_value=0)
    worker.run_once = Mock(return_value=None)
    stopping = Mock()
    stopping.is_set.side_effect = [False, False, True]
    configured = Mock(side_effect=[RuntimeError("configuration read failed"), {"screening": True}])
    monkeypatch.setattr(screening, "configured_capabilities", configured)
    worker.run_until_stopped(stopping, poll_seconds=2)
    assert configured.call_count == 2
    worker._db.rollback.assert_called_once_with()
    worker.reap_expired_leases.assert_called_once_with()
    worker.run_once.assert_called_once_with()
    assert stopping.wait.call_args_list == [call(2), call(2)]
    assert "configuration read failed" in caplog.text
