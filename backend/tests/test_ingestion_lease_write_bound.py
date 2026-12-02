"""A heartbeat gives up within its lock bound on a job row another session holds."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.workers import job_queue
from app.workers.attempt_updates import CONTROL_LOCK_TIMEOUT_MS
from app.workers.ingestion import INGESTION_KIND
from tests.ingestion_job_fixtures import _enqueue_timeseries_job, _write_timeseries

pytestmark = pytest.mark.integration


def test_a_heartbeat_gives_up_on_a_job_row_another_session_holds(guarded_database, tmp_path: Path):
    csv_path = tmp_path / "held-heartbeat.csv"
    _write_timeseries(csv_path)
    _enqueue_timeseries_job(guarded_database.database_url, csv_path, "held-heartbeat")
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            claim = job_queue.claim(db, INGESTION_KIND, owner="held-heartbeat")
            db.commit()
        assert claim is not None
        with (
            Session(engine) as holder,
            Session(engine) as db,
            ThreadPoolExecutor(max_workers=1) as workers,
        ):
            holder.execute(
                text("SELECT 1 FROM jobs WHERE id = :id FOR NO KEY UPDATE"),
                {"id": claim.job_id},
            )
            beat = workers.submit(job_queue.heartbeat, db, claim)
            try:
                with pytest.raises(DBAPIError) as refused:
                    beat.result(timeout=CONTROL_LOCK_TIMEOUT_MS / 1000 + 15)
            finally:
                holder.rollback()

        assert refused.value.orig.sqlstate == "55P03"
    finally:
        engine.dispose()
