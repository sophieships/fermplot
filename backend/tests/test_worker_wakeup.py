"""Tests for the ingestion worker's queue wakeup over LISTEN and polling."""

import time

import psycopg
import pytest
from sqlalchemy import create_engine

from app.workers.ingestion import (
    IngestionQueueWakeup,
    listener_dsn,
)


class _FakeListenerConnection:
    def __init__(self, *, notification=False, unlisten_error=None, wait_error=None):
        self.statements = []
        self.closed = 0
        self._notification = notification
        self._unlisten_error = unlisten_error
        self._wait_error = wait_error

    def execute(self, statement):
        rendered = statement.as_string()
        self.statements.append(rendered)
        if self._unlisten_error is not None and "UNLISTEN" in rendered:
            raise self._unlisten_error

    def notifies(self, *, timeout, stop_after):
        if self._wait_error is not None:
            raise self._wait_error
        if self._notification:
            yield object()

    def close(self):
        self.closed += 1


@pytest.mark.parametrize(
    "failure",
    [OSError("connection refused"), psycopg.OperationalError("too many connections")],
)
def test_wakeup_polls_and_backs_off_when_the_listener_cannot_connect(failure):
    attempts = []

    def refuse(dsn):
        attempts.append(dsn)
        raise failure

    wakeup = IngestionQueueWakeup(
        "postgresql://listener@localhost/fermplot",
        poll_seconds=0.01,
        connect=refuse,
    )

    assert wakeup.wait() is False
    assert wakeup.wait() is False
    assert attempts == ["postgresql://listener@localhost/fermplot"]
    wakeup.close()


def test_wakeup_backoff_is_bounded_and_resets_after_a_subscription():
    connection = _FakeListenerConnection()
    wakeup = IngestionQueueWakeup(
        "postgresql://x",
        poll_seconds=0.0,
        connect=lambda dsn: connection,
    )

    for _ in range(2000):
        wakeup._back_off()
    assert wakeup._retry_after - time.monotonic() <= 60.0

    wakeup._retry_after = 0.0
    assert wakeup.wait() is False
    assert wakeup._failures == 0
    assert connection.statements == ['LISTEN "fermplot_ingestion_jobs"']


def test_wakeup_backs_off_when_every_wait_drops_after_subscribing():
    opened = []

    def connect(dsn):
        connection = _FakeListenerConnection(
            wait_error=psycopg.OperationalError("server closed the connection")
        )
        opened.append(connection)
        return connection

    wakeup = IngestionQueueWakeup("postgresql://x", poll_seconds=0.0, connect=connect)

    for _ in range(4):
        wakeup._retry_after = 0.0
        assert wakeup.wait() is False

    assert wakeup._failures == 4
    assert len(opened) == 4
    assert all(connection.closed == 1 for connection in opened)


def test_wakeup_reports_a_notification_and_unsubscribes_on_close():
    connection = _FakeListenerConnection(notification=True)
    wakeup = IngestionQueueWakeup(
        "postgresql://x",
        poll_seconds=0.0,
        connect=lambda dsn: connection,
    )

    assert wakeup.wait() is True

    wakeup.close()
    wakeup.close()

    assert connection.statements == [
        'LISTEN "fermplot_ingestion_jobs"',
        'UNLISTEN "fermplot_ingestion_jobs"',
    ]
    assert connection.closed == 1


def test_wakeup_closes_the_connection_when_unsubscribing_fails():
    connection = _FakeListenerConnection(
        unlisten_error=psycopg.OperationalError("connection lost")
    )
    wakeup = IngestionQueueWakeup(
        "postgresql://x",
        poll_seconds=0.0,
        connect=lambda dsn: connection,
    )
    assert wakeup.wait() is False

    wakeup.close()

    assert connection.closed == 1


def test_listener_dsn_accepts_only_postgresql_binds():
    assert listener_dsn(None) is None
    assert listener_dsn(object()) is None
    assert listener_dsn(create_engine("sqlite://")) is None

    dsn = listener_dsn(create_engine("postgresql+psycopg://u:secret@h:5432/d"))

    assert dsn == "postgresql://u:secret@h:5432/d"


def test_wakeup_polls_without_a_postgresql_bind():
    assert IngestionQueueWakeup(None, poll_seconds=0.01).wait() is False
