"""Tests for the ingestion worker's engine and process wiring."""

import pytest

from app.workers import engine as worker_engine
from app.workers import __main__ as worker_main
from app.workers.engine import (
    WORKER_APPLICATION_NAME,
    WORKER_IDLE_IN_TRANSACTION_TIMEOUT_MS,
    WORKER_LOCK_TIMEOUT_MS,
    WORKER_STATEMENT_TIMEOUT_MS,
    create_worker_engine,
    worker_session_options,
)

WORKER_DATABASE_URL = "postgresql+psycopg://test:test@localhost:5532/test"


def test_worker_engine_configuration(monkeypatch: pytest.MonkeyPatch):
    captured: dict[str, object] = {}
    fake_engine = object()

    def fake_create_engine(url: str, **kwargs: object) -> object:
        captured["url"] = url
        captured["kwargs"] = kwargs
        return fake_engine

    monkeypatch.setattr(worker_engine, "create_engine", fake_create_engine)

    assert create_worker_engine(WORKER_DATABASE_URL) is fake_engine
    assert captured == {
        "url": WORKER_DATABASE_URL,
        "kwargs": {
            "pool_size": worker_engine.POOL_SIZE,
            "max_overflow": worker_engine.POOL_MAX_OVERFLOW,
            "pool_timeout": worker_engine.POOL_TIMEOUT,
            "pool_pre_ping": True,
            # A DBAPI error otherwise logs whole measurement rows from a bulk insert.
            "hide_parameters": True,
            "connect_args": {
                "options": worker_session_options(),
                "application_name": WORKER_APPLICATION_NAME,
            },
        },
    }


def test_worker_timeouts_are_ordered_and_plausible():
    assert 0 < WORKER_LOCK_TIMEOUT_MS < WORKER_IDLE_IN_TRANSACTION_TIMEOUT_MS
    assert WORKER_IDLE_IN_TRANSACTION_TIMEOUT_MS < WORKER_STATEMENT_TIMEOUT_MS
    assert 60_000 <= WORKER_STATEMENT_TIMEOUT_MS <= 3_600_000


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

    assert worker_main.main() == 0
    assert fake_engine.disposed is True
    assert built["bind"] is fake_engine
    assert built["autocommit"] is False
    assert built["db"] is sessions[0]
    assert built["db"].closed is True
    assert built["heartbeat_session_factory"]() is sessions[1]
    assert built["actor"] == "ingestion-worker"
