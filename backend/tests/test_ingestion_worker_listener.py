"""PostgreSQL tests for the worker's listener connection and control sessions."""

from __future__ import annotations

import threading
import time
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session
from sqlalchemy.pool import QueuePool

from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID
from app.models.domain import Run, UploadedFile
from app.workers.engine import (
    WORKER_APPLICATION_NAME,
    WORKER_IDLE_IN_TRANSACTION_TIMEOUT_MS,
    WORKER_LOCK_TIMEOUT_MS,
    WORKER_STATEMENT_TIMEOUT_MS,
    create_worker_engine,
)
from app.workers.ingestion import (
    INGESTION_NOTIFY_CHANNEL,
    LISTENER_APPLICATION_NAME,
    IngestionQueueWakeup,
    IngestionWorker,
    listener_dsn,
)

pytestmark = pytest.mark.integration

_DEADLINE_SECONDS = 20.0

_LISTENER_PIDS = (
    "SELECT pid FROM pg_stat_activity"
    " WHERE datname = current_database() AND application_name = %s"
)
_WORKER_SESSIONS = (
    "SELECT count(*) FROM pg_stat_activity"
    " WHERE datname = current_database() AND application_name = %s"
)
_WORKER_HELD_TRANSACTIONS = (
    "SELECT count(*) FROM pg_stat_activity"
    " WHERE datname = current_database() AND application_name = %s"
    " AND state = 'idle in transaction'"
    " AND xact_start < now() - interval '1 second'"
)
_BACKEND_STATE = "SELECT state FROM pg_stat_activity WHERE pid = %s"
_BACKEND_TABLE_LOCKS = (
    "SELECT c.relname FROM pg_locks l JOIN pg_class c ON c.oid = l.relation"
    " WHERE l.pid = %s AND c.relname = 'ingestion_jobs'"
)


def _listener_pids(control: Connection) -> list[int]:
    return [
        row[0]
        for row in control.exec_driver_sql(
            _LISTENER_PIDS,
            (LISTENER_APPLICATION_NAME,),
        ).fetchall()
    ]


def _notify(control: Connection) -> None:
    control.exec_driver_sql(
        "SELECT pg_notify(%s, %s)",
        (INGESTION_NOTIFY_CHANNEL, str(uuid4())),
    )


def test_wakeup_leaves_pooled_sessions_transactional(guarded_database) -> None:
    engine = create_engine(
        guarded_database.database_url,
        poolclass=QueuePool,
        pool_size=1,
        max_overflow=0,
    )
    admin = create_engine(guarded_database.database_url, isolation_level="AUTOCOMMIT")
    wakeup = IngestionQueueWakeup(listener_dsn(engine), poll_seconds=0.2)
    run_id = uuid4()
    uploaded_file_id = uuid4()
    try:
        assert wakeup.wait() is False
        with admin.connect() as control:
            assert len(_listener_pids(control)) == 1

        with Session(engine) as db:
            driver_connection = db.connection().connection.driver_connection
            assert driver_connection.autocommit is False
            db.add(
                Run(
                    id=run_id,
                    workspace_id=LEGACY_QUARANTINE_ID,
                    name="listener-pool-of-one",
                    status="draft",
                    timezone="UTC",
                )
            )
            db.add(
                UploadedFile(
                    id=uploaded_file_id,
                    workspace_id=LEGACY_QUARANTINE_ID,
                    filename="listener-pool-of-one.csv",
                    file_path="/tmp/listener-pool-of-one.csv",
                    file_size=1,
                    status="processing",
                )
            )
            db.flush()
            db.rollback()

        with Session(engine) as db:
            assert db.get(Run, run_id) is None
            assert db.get(UploadedFile, uploaded_file_id) is None
    finally:
        wakeup.close()
        admin.dispose()
        engine.dispose()


def test_pooled_connections_never_listen(guarded_database) -> None:
    engine = create_engine(
        guarded_database.database_url,
        poolclass=QueuePool,
        pool_size=2,
        max_overflow=0,
    )
    wakeup = IngestionQueueWakeup(listener_dsn(engine), poll_seconds=0.5)
    try:
        assert wakeup.wait() is False

        with engine.connect() as first, engine.connect() as second:
            for connection in (first, second):
                listening = connection.exec_driver_sql(
                    "SELECT pg_listening_channels()"
                ).fetchall()
                assert listening == []
            _notify(first)
            first.commit()

        assert wakeup.wait() is True
    finally:
        wakeup.close()
        engine.dispose()


def test_listener_recovers_after_its_backend_is_terminated(guarded_database) -> None:
    engine = create_engine(guarded_database.database_url)
    admin = create_engine(guarded_database.database_url, isolation_level="AUTOCOMMIT")
    wakeup = IngestionQueueWakeup(listener_dsn(engine), poll_seconds=0.5)
    try:
        with Session(engine) as science, admin.connect() as control:
            science_pid = science.execute(text("SELECT pg_backend_pid()")).scalar_one()
            assert wakeup.wait() is False
            terminated = _listener_pids(control)
            assert len(terminated) == 1
            control.exec_driver_sql(
                "SELECT pg_terminate_backend(%s)",
                (terminated[0],),
            )

            deadline = time.monotonic() + _DEADLINE_SECONDS
            resubscribed: list[int] = []
            while time.monotonic() < deadline:
                wakeup.wait()
                resubscribed = _listener_pids(control)
                if resubscribed and resubscribed != terminated:
                    break
            assert resubscribed and resubscribed != terminated

            _notify(control)
            assert wakeup.wait() is True
            assert (
                science.execute(text("SELECT pg_backend_pid()")).scalar_one()
                == science_pid
            )
    finally:
        wakeup.close()
        admin.dispose()
        engine.dispose()


def test_idle_worker_holds_no_transaction_and_closes_its_listener(
    guarded_database,
) -> None:
    engine = create_worker_engine(guarded_database.database_url)
    admin = create_engine(guarded_database.database_url, isolation_level="AUTOCOMMIT")
    stopping = threading.Event()
    db = Session(engine)
    worker = IngestionWorker(db, worker_id="listener-hygiene-worker")
    loop = threading.Thread(
        target=worker.run_until_stopped,
        args=(stopping.is_set,),
        kwargs={"poll_seconds": 0.25},
    )
    loop.start()
    try:
        with admin.connect() as control:
            deadline = time.monotonic() + _DEADLINE_SECONDS
            while time.monotonic() < deadline and not _listener_pids(control):
                time.sleep(0.05)
            assert _listener_pids(control)

            held = []
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                held.append(
                    control.exec_driver_sql(
                        _WORKER_HELD_TRANSACTIONS,
                        (WORKER_APPLICATION_NAME,),
                    ).scalar_one()
                )
                time.sleep(0.05)
            assert held and max(held) == 0
            assert (
                control.exec_driver_sql(
                    _WORKER_SESSIONS,
                    (WORKER_APPLICATION_NAME,),
                ).scalar_one()
                >= 1
            )
    finally:
        stopping.set()
        loop.join(timeout=_DEADLINE_SECONDS)
        db.close()

    assert not loop.is_alive()
    try:
        with admin.connect() as control:
            deadline = time.monotonic() + _DEADLINE_SECONDS
            while time.monotonic() < deadline and _listener_pids(control):
                time.sleep(0.05)
            assert _listener_pids(control) == []
    finally:
        admin.dispose()
        engine.dispose()


def test_control_reads_release_their_snapshot(guarded_database) -> None:
    engine = create_worker_engine(guarded_database.database_url)
    admin = create_engine(guarded_database.database_url, isolation_level="AUTOCOMMIT")
    try:
        with Session(engine) as db, admin.connect() as control:
            worker = IngestionWorker(db, worker_id="control-hygiene-worker")
            pid = db.execute(text("SELECT pg_backend_pid()")).scalar_one()
            db.rollback()

            for control_read in (worker.reap_expired_leases, worker.claim_next):
                assert not control_read()
                assert db.in_transaction() is False
                state = control.exec_driver_sql(_BACKEND_STATE, (pid,)).scalar_one()
                assert state == "idle"
                locks = control.exec_driver_sql(
                    _BACKEND_TABLE_LOCKS, (pid,)
                ).fetchall()
                assert locks == []
    finally:
        admin.dispose()
        engine.dispose()


def test_worker_sessions_carry_the_role_timeouts(guarded_database) -> None:
    engine = create_worker_engine(guarded_database.database_url)
    settings = text(
        "SELECT name, setting FROM pg_settings WHERE name = ANY(:names) ORDER BY name"
    )
    names = [
        "idle_in_transaction_session_timeout",
        "lock_timeout",
        "statement_timeout",
    ]
    worker_settings = [
        (
            "idle_in_transaction_session_timeout",
            str(WORKER_IDLE_IN_TRANSACTION_TIMEOUT_MS),
        ),
        ("lock_timeout", str(WORKER_LOCK_TIMEOUT_MS)),
        ("statement_timeout", str(WORKER_STATEMENT_TIMEOUT_MS)),
    ]
    try:
        with Session(engine) as db:
            assert db.execute(settings, {"names": names}).all() == worker_settings
    finally:
        engine.dispose()

    api_engine = create_engine(guarded_database.database_url)
    try:
        with Session(api_engine) as db:
            unbounded = db.execute(settings, {"names": names}).all()
    finally:
        api_engine.dispose()

    assert [name for name, _ in unbounded] == names
    for (name, api_value), (_, worker_value) in zip(unbounded, worker_settings):
        assert api_value != worker_value, name
