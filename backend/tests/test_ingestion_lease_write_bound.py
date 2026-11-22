"""A lease write gives up within its lock bound on a job row another session holds."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.services.attempt_lease import LEASE_WRITE_LOCK_TIMEOUT_MS
from app.workers.ingestion import IngestionWorker
from tests.test_ingestion_worker_lease import _INSERT_JOB, _job_values, _seed_source

pytestmark = pytest.mark.integration


def test_a_heartbeat_gives_up_on_a_job_row_another_session_holds(guarded_database):
    seeding = create_engine(guarded_database.migration_database_url)
    engine = create_engine(guarded_database.database_url)
    owner, token, now = "held-heartbeat", uuid4(), datetime.now(timezone.utc)
    try:
        job = _job_values(
            _seed_source(seeding),
            status="running",
            lease_owner=owner,
            lease_token=token,
            lease_expires_at=now + timedelta(minutes=5),
            heartbeat_at=now,
        )
        with seeding.begin() as conn:
            conn.execute(_INSERT_JOB, job)
        with (
            Session(engine) as holder,
            Session(engine) as db,
            ThreadPoolExecutor(max_workers=1) as workers,
        ):
            holder.execute(
                text("SELECT 1 FROM ingestion_jobs WHERE id = :id FOR NO KEY UPDATE"),
                {"id": job["id"]},
            )
            beat = workers.submit(IngestionWorker(db, worker_id=owner).heartbeat, job["id"], token)
            try:
                with pytest.raises(DBAPIError) as refused:
                    beat.result(timeout=LEASE_WRITE_LOCK_TIMEOUT_MS / 1000 + 15)
            finally:
                holder.rollback()

        assert refused.value.orig.sqlstate == "55P03"
    finally:
        engine.dispose()
        seeding.dispose()
