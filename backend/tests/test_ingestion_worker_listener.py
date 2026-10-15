"""PostgreSQL tests for the worker's listener connection and control sessions."""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import QueuePool

from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID
from app.models.domain import (
    DataSource,
    IngestionJob,
    MeasurementRaw,
    Run,
    UploadedFile,
)
from app.workers.engine import (
    WORKER_APPLICATION_NAME,
    WORKER_IDLE_IN_TRANSACTION_TIMEOUT_MS,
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


def test_a_heartbeat_commits_beside_an_open_science_transaction(guarded_database) -> None:
    engine = create_worker_engine(guarded_database.database_url)
    factory = sessionmaker(bind=engine)
    ids = {}
    try:
        with factory() as db:
            ids["run"] = uuid4()
            ids["file"] = uuid4()
            ids["source"] = uuid4()
            db.add(
                Run(
                    id=ids["run"],
                    workspace_id=LEGACY_QUARANTINE_ID,
                    name="heartbeat-wait",
                    status="draft",
                    timezone="UTC",
                )
            )
            db.flush()
            db.add(
                UploadedFile(
                    id=ids["file"],
                    workspace_id=LEGACY_QUARANTINE_ID,
                    filename="heartbeat-wait.csv",
                    file_path="/tmp/heartbeat-wait.csv",
                    file_size=1,
                    status="processing",
                )
            )
            db.flush()
            db.add(
                DataSource(
                    id=ids["source"],
                    workspace_id=LEGACY_QUARANTINE_ID,
                    run_id=ids["run"],
                    uploaded_file_id=ids["file"],
                    source_type="csv_upload",
                    source_kind="timeseries",
                    source_name="heartbeat-wait.csv",
                    checksum=f"hb-{uuid4()}",
                )
            )
            claimed_at = datetime.now(timezone.utc)
            job = IngestionJob(
                data_source_id=ids["source"],
                status="running",
                current_step="claimed",
                step_details={"workspace_id": str(LEGACY_QUARANTINE_ID)},
                lease_owner="heartbeat-wait-worker",
                lease_token=uuid4(),
                lease_expires_at=claimed_at + timedelta(seconds=60),
                heartbeat_at=claimed_at,
            )
            db.add(job)
            db.commit()
            job_id = job.id

        science = factory()
        try:
            science.add(
                MeasurementRaw(
                    job_id=job_id,
                    data_source_id=ids["source"],
                    row_index=0,
                    column_name="x",
                    value_raw="1",
                    value_numeric=1.0,
                    time_raw="0",
                )
            )
            science.flush()

            outcome: dict[str, object] = {}

            def renew() -> None:
                try:
                    with factory() as heartbeat:
                        heartbeat.query(IngestionJob).filter(
                            IngestionJob.id == job_id
                        ).update(
                            {"heartbeat_at": datetime.now(timezone.utc)},
                            synchronize_session=False,
                        )
                        heartbeat.commit()
                    outcome["renewed"] = True
                except Exception as exc:  # noqa: BLE001 - the failure is the finding
                    outcome["error"] = f"{type(exc).__name__}: {exc}"

            thread = threading.Thread(target=renew)
            thread.start()
            thread.join(timeout=_DEADLINE_SECONDS)
            renewed_before_science_committed = not thread.is_alive()
            science.commit()
        finally:
            science.close()

        # The lineage triggers take FOR KEY SHARE on the job row (#639), which the
        # heartbeat's non-key UPDATE does not conflict with. Under FOR SHARE this
        # renewal blocks until the science transaction ends, and a lock_timeout on
        # the shared worker engine would turn that wait into a failed heartbeat.
        assert renewed_before_science_committed
        assert outcome == {"renewed": True}
        with factory() as db:
            assert db.get(IngestionJob, job_id).heartbeat_at is not None
    finally:
        engine.dispose()


def test_worker_sessions_carry_the_role_timeouts(guarded_database) -> None:
    engine = create_worker_engine(guarded_database.database_url)
    settings = text(
        "SELECT name, setting FROM pg_settings WHERE name = ANY(:names) ORDER BY name"
    )
    names = ["idle_in_transaction_session_timeout", "lock_timeout", "statement_timeout"]
    try:
        with Session(engine) as db:
            worker_values = dict(db.execute(settings, {"names": names}).all())
    finally:
        engine.dispose()

    api_engine = create_engine(guarded_database.database_url)
    try:
        with Session(api_engine) as db:
            api_values = dict(db.execute(settings, {"names": names}).all())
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
