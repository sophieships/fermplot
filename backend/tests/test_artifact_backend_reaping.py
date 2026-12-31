"""The reaper ends a claim's orphaned scientific backend before its slot or job moves on."""

from contextlib import contextmanager, suppress
from datetime import timedelta
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.workers import job_backends, job_queue
from app.workers.attempt_updates import control_engine
from app.workers.job_queue import transact
from tests.artifact_fixtures import (
    _async_refresh,
    _created_artifact,
    _database_url,
    _detail,
    _held,
    _job,
    _timeseries_spec,
    materialize,
)
from tests.artifact_fixtures import (
    claim_materialization as _claim,
)
from tests.artifact_fixtures import (
    release_materialization as _release,
)
from tests.artifact_fixtures import (
    series_study as series_study,
)

pytestmark = [pytest.mark.integration, pytest.mark.cold_start]

_CLAIM_STAMPS = ("claimed_at", "lease_expires_at", "sql_deadline_at", "wall_deadline_at")


@contextmanager
def _registered_backend(series_study, claim):
    """Register a live scientific connection on the claimed job; yield its backend PID."""
    science = control_engine(_database_url(series_study.engine), "fermplot-artifact-orphan")
    connection = science.connect()
    try:
        assert transact(
            series_study.engine,
            lambda db: job_backends.register_backend(
                db, claim, connection, "fermplot-artifact-orphan"
            ),
        )
        yield _job(series_study.engine, claim.job_id).backend_pid
    finally:
        # The reaper proved this backend absent by terminating it, so closing the
        # client side of that same connection reports the shutdown it caused.
        with suppress(OperationalError):
            connection.close()
        science.dispose()


def _backends(engine, pid):
    with engine.connect() as connection:
        return connection.execute(
            text("SELECT count(*) FROM pg_stat_activity WHERE pid = :pid"), {"pid": pid}
        ).scalar_one()


def test_a_failed_claim_keeps_its_shared_slot_until_its_backend_is_gone(series_study):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    _async_refresh(series_study, artifact_id)
    claim = _claim(series_study.engine)

    with _registered_backend(series_study, claim) as backend_pid:
        state = _release(series_study.engine, claim, "internal_error", backend_confirmed=False)
        with Session(series_study.engine) as db:
            assert state == "failed"
            assert [row.job_id for row in _held(db)] == [claim.job_id]

        assert transact(series_study.engine, job_queue.reap) == 1

    with Session(series_study.engine) as db:
        assert _held(db) == []
    assert _backends(series_study.engine, backend_pid) == 0


def test_the_reaper_requeues_an_orphaned_claim_and_ends_its_backend(series_study, backdate_row):
    artifact_id = _created_artifact(series_study, _timeseries_spec(series_study))
    head = _detail(series_study, artifact_id)["head_materialization"]["id"]
    accepted = _async_refresh(series_study, artifact_id)
    request_id = UUID(accepted.json()["result"]["id"])
    claim = _claim(series_study.engine)

    with _registered_backend(series_study, claim) as backend_pid:
        backdate_row("jobs", request_id, timedelta(seconds=121), *_CLAIM_STAMPS)
        assert transact(series_study.engine, job_queue.reap) == 1

    job = _job(series_study.engine, request_id)
    assert (job.state, job.attempt_count, job.backend_pid) == ("queued", 1, None)
    with Session(series_study.engine) as db:
        assert _held(db) == []
    assert _backends(series_study.engine, backend_pid) == 0, (
        "the registered science backend must be proven absent"
    )
    assert materialize(claim, series_study.engine) == "lease_lost"
    assert _detail(series_study, artifact_id)["head_materialization"]["id"] == head
    assert materialize(_claim(series_study.engine), series_study.engine) is None
