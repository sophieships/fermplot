"""Report exports stamp and measure leases, deadlines and heartbeats on the database clock."""

import threading
from contextlib import contextmanager
from datetime import timedelta
from time import monotonic
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models.domain import ReportExportAttempt, ReportExportRequest
from app.workers import export_supervisor
from app.workers.export_control import (
    attempt_refused,
    expire_lost_attempts,
    finalize_attempt,
    heartbeat_attempt,
    heartbeat_worker,
    register_worker,
)
from tests.database_synchronization import wait_for_blocked_session
from tests.export_control_fixtures import (
    BUILD,
    HOST,
    PROFILE,
    _claim,
    _lapse_lease,
    await_database_clock,
    skew_host_clock,
)
from tests.report_export_fixtures import exports as exports
from tests.report_export_fixtures import register_worker as register_fresh_worker

pytestmark = [pytest.mark.core, pytest.mark.integration]

AHEAD = timedelta(hours=1)
BEHIND = -timedelta(hours=1)


def _database_clock(db):
    return db.scalar(select(func.clock_timestamp()))


def _queue(exports) -> None:
    register_fresh_worker(exports.engine)
    assert exports.request().status_code == 202


def test_a_live_lease_outlasts_an_application_clock_behind_the_database(exports, monkeypatch):
    _queue(exports)
    skew_host_clock(monkeypatch, BEHIND)
    with Session(exports.engine) as db:
        before = _database_clock(db)
        claim = _claim(db)
        assert heartbeat_attempt(db, claim) is True
        after = _database_clock(db)
        assert expire_lost_attempts(db) == 0
        assert attempt_refused(db, claim) is None
        attempt = db.get_one(ReportExportAttempt, claim.attempt_id)
        assert before <= attempt.claimed_at <= attempt.heartbeat_at <= after
        assert attempt.wall_deadline_at - attempt.claimed_at == timedelta(seconds=120)
        assert attempt.lease_expires_at - attempt.heartbeat_at == timedelta(seconds=30)
        assert finalize_attempt(
            db,
            request_id=claim.request_id,
            attempt_id=claim.attempt_id,
            token=claim.token,
            code="render_failed",
            exit_confirmed=True,
        ) == "failed"
        db.commit()
        attempt = db.get_one(ReportExportAttempt, claim.attempt_id)
        assert after <= attempt.finished_at == attempt.released_at <= _database_clock(db)


def test_a_lapsed_lease_is_not_kept_by_an_application_clock_ahead(exports, monkeypatch):
    _queue(exports)
    skew_host_clock(monkeypatch, AHEAD)
    with Session(exports.engine) as db:
        claim = _claim(db, lease_seconds=1)
        claimed = _database_clock(db)
        await_database_clock(db, claimed + timedelta(seconds=1))
        db.rollback()
        assert expire_lost_attempts(db) == 1
        attempt = db.get_one(ReportExportAttempt, claim.attempt_id)
        assert claimed < attempt.finished_at <= _database_clock(db)
        assert db.get_one(ReportExportRequest, claim.request_id).state == "queued"


def _expire_lost(engine, _claim) -> None:
    with Session(engine) as db:
        assert expire_lost_attempts(db) == 1


def _finalize(engine, claim) -> None:
    with Session(engine) as db:
        assert finalize_attempt(
            db,
            request_id=claim.request_id,
            attempt_id=claim.attempt_id,
            token=claim.token,
            code="render_failed",
            exit_confirmed=True,
        ) == "failed"
        db.commit()


@pytest.mark.parametrize(("close", "spent"), [(_expire_lost, 2), (_finalize, 0)])
def test_a_failed_request_finishes_no_earlier_than_its_own_lock(exports, close, spent):
    _queue(exports)
    with Session(exports.engine) as db:
        for _ in range(spent):
            _lapse_lease(db, _claim(db).attempt_id)
            assert expire_lost_attempts(db) == 1
        claim = _claim(db)
        if close is _expire_lost:
            _lapse_lease(db, claim.attempt_id)
        db.commit()
    with Session(exports.engine) as holder:
        holder.get_one(ReportExportRequest, claim.request_id, with_for_update=True)
        closer = threading.Thread(target=close, args=(exports.engine, claim))
        closer.start()
        wait_for_blocked_session(holder)
        released = _database_clock(holder)
        holder.commit()
    closer.join(30)
    with Session(exports.engine) as db:
        request = db.get_one(ReportExportRequest, claim.request_id)
        attempt = db.get_one(ReportExportAttempt, claim.attempt_id)
        assert request.state == "failed"
        assert attempt.finished_at < released <= request.finished_at


def test_a_worker_on_a_lagging_clock_stays_fresh_for_enqueue(exports, monkeypatch):
    skew_host_clock(monkeypatch, BEHIND)
    instance = uuid4()
    with Session(exports.engine) as db:
        register_worker(
            db,
            service_instance_id=instance,
            host=HOST,
            pid=4242,
            renderer_profile=PROFILE,
            renderer_build=BUILD,
            sandbox="namespace",
        )
    assert exports.request().status_code == 202
    with Session(exports.engine) as db:
        db.execute(
            text(
                "UPDATE report_export_workers SET started_at = clock_timestamp() - interval"
                " '2 hours', heartbeat_at = clock_timestamp() - interval '1 hour'"
            )
        )
        db.commit()
    assert exports.request().status_code == 503
    with Session(exports.engine) as db:
        assert heartbeat_worker(db, instance) is True
    assert exports.request().status_code == 202


def test_the_supervisor_times_the_render_from_the_database_deadline(
    exports, monkeypatch, tmp_path
):
    _queue(exports)
    monkeypatch.setattr(export_supervisor, "process_start_ticks", lambda pid: 1)
    supervisor = export_supervisor.ExportSupervisor(
        exports.engine,
        host=HOST,
        service_instance_id=HOST.service_instance_id,
        renderer_build=BUILD,
        render_command=[],
        temp_root=tmp_path,
    )
    remaining = []

    @contextmanager
    def guard(temp_root, *, prefix, deadline):
        remaining.append(deadline - monotonic())
        yield SimpleNamespace(deadline=deadline)

    monkeypatch.setattr(export_supervisor, "guard_attempt", guard)
    monkeypatch.setattr(supervisor, "_render_and_attach", lambda *args: "rendered")
    with Session(exports.engine) as db:
        claim = _claim(db)
    skew_host_clock(monkeypatch, AHEAD)
    supervisor.run_attempt(claim)
    assert len(remaining) == 1 and 100 < remaining[0] <= 120
