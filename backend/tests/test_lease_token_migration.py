"""Revision lease_token_20260904_01 makes every existing job row a legal lifecycle state."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from app.db.test_database import reset_test_database

BACKEND_ROOT = Path(__file__).resolve().parents[1]
PREVIOUS_REVISION = "unit_resolution_20260904_01"
LEASE_REVISION = "lease_token_20260904_01"
ORPHANED_LEASE_OWNER = "pre-lease-token-orphan"

WORKSPACE = "00000000-0000-4000-8000-000000000099"
RUN = "68900000-0000-4000-8000-0000000000b1"

_RUN_SQL = f"""
INSERT INTO runs (id, workspace_id, name, status)
VALUES ('{RUN}', '{WORKSPACE}', 'lease token cleanup run', 'completed');
"""

_SOURCE_SQL = """
INSERT INTO data_sources (id, workspace_id, run_id, source_type, source_name)
VALUES (:source_id, :workspace_id, :run_id, 'csv_upload', :source_name)
"""

# Written before the constraints exist, so it names the columns the cleanup reads.
_JOB_SQL = """
INSERT INTO ingestion_jobs
    (id, data_source_id, status, completed_at, updated_at,
     lease_owner, lease_expires_at, heartbeat_at, claimed_at)
VALUES
    (:id, :data_source_id, :status, :completed_at, :updated_at,
     :lease_owner, :lease_expires_at, :heartbeat_at, :claimed_at)
"""


def _alembic(target, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "alembic", *arguments],
        cwd=BACKEND_ROOT,
        env=target.child_environment(),
        capture_output=True,
        text=True,
        check=False,
    )


def _prepared_target(guarded_database, suffix: str):
    target = guarded_database.for_sibling_database(
        f"{guarded_database.target.database}_{suffix}"
    )
    reset_test_database(target)
    previous = _alembic(target, "upgrade", PREVIOUS_REVISION)
    assert previous.returncode == 0, previous.stderr
    return target


def _seed_job(connection, label: str, **overrides) -> str:
    source_id = str(uuid4())
    job_id = str(uuid4())
    connection.execute(
        text(_SOURCE_SQL),
        {
            "source_id": source_id,
            "workspace_id": WORKSPACE,
            "run_id": RUN,
            "source_name": label,
        },
    )
    values = {
        "id": job_id,
        "data_source_id": source_id,
        "status": "pending",
        "completed_at": None,
        "updated_at": "2026-09-01T00:00:00+00:00",
        "lease_owner": None,
        "lease_expires_at": None,
        "heartbeat_at": None,
        "claimed_at": None,
    }
    values.update(overrides)
    connection.execute(text(_JOB_SQL), values)
    return job_id


def _job_row(connection, job_id: str) -> dict[str, object]:
    row = connection.execute(
        text(
            "SELECT status, completed_at, lease_owner, lease_token,"
            " lease_expires_at, heartbeat_at, error_detail"
            " FROM ingestion_jobs WHERE id = :id"
        ),
        {"id": job_id},
    ).mappings().one()
    return dict(row)


@pytest.mark.integration
def test_upgrade_leaves_every_existing_job_in_a_legal_lifecycle_state(guarded_database):
    target = _prepared_target(guarded_database, "lease_token_cleanup")
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(text(_RUN_SQL))
            unknown_status = _seed_job(connection, "unknown status", status="archived")
            terminal_leased = _seed_job(
                connection,
                "terminal still leased",
                status="completed",
                completed_at="2026-09-01T00:00:00+00:00",
                lease_owner="worker-that-ended",
                lease_expires_at="2026-09-01T00:00:00+00:00",
                heartbeat_at="2026-09-01T00:00:00+00:00",
            )
            terminal_undated = _seed_job(
                connection,
                "terminal with no completion",
                status="dead_letter",
                updated_at="2026-09-02T00:00:00+00:00",
            )
            running_leased = _seed_job(
                connection,
                "running and leased",
                status="running",
                lease_owner="live-worker",
                claimed_at="2026-09-03T00:00:00+00:00",
            )
            running_half_leased = _seed_job(
                connection,
                "running with half a lease",
                status="running",
                lease_expires_at="2026-09-03T00:00:00+00:00",
            )
            inline_running = _seed_job(connection, "inline pipeline run", status="running")

        upgrade = _alembic(target, "upgrade", LEASE_REVISION)
        assert upgrade.returncode == 0, upgrade.stderr

        with engine.connect() as connection:
            folded = _job_row(connection, unknown_status)
            assert folded["status"] == "failed"
            assert folded["completed_at"] is not None
            assert folded["error_detail"]["pre_lease_token_status"] == "archived"

            released = _job_row(connection, terminal_leased)
            assert released["status"] == "completed"
            assert released["lease_owner"] is None
            assert released["lease_token"] is None
            assert released["lease_expires_at"] is None
            assert released["heartbeat_at"] is None

            dated = _job_row(connection, terminal_undated)
            assert dated["completed_at"].isoformat() == "2026-09-02T00:00:00+00:00"

            fenced = _job_row(connection, running_leased)
            assert fenced["lease_owner"] == "live-worker"
            assert fenced["lease_token"] is not None
            assert fenced["lease_expires_at"] is not None
            assert fenced["heartbeat_at"].isoformat() == "2026-09-03T00:00:00+00:00"

            # An owner rather than NULL fields: without one the reaper's
            # lease_expires_at filter never sees the row again and the source keeps
            # its uq_ingestion_jobs_active_source slot for good.
            adopted = _job_row(connection, running_half_leased)
            assert adopted["lease_owner"] == ORPHANED_LEASE_OWNER
            assert adopted["lease_token"] is not None
            assert adopted["lease_expires_at"] is not None

            inline = _job_row(connection, inline_running)
            assert inline["status"] == "running"
            assert inline["lease_owner"] is None
            assert inline["lease_token"] is None
            assert inline["lease_expires_at"] is None
            assert inline["heartbeat_at"] is None
    finally:
        engine.dispose()
