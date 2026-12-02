"""Revision ingestion_job_kind_20261122_01 moves each queued generation's queue state onto a job."""

import json
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID
from app.workers import job_queue
from app.workers.ingestion import INGESTION_KIND
from tests.migration_fixtures import _alembic, _refused
from tests.migration_fixtures import migrated_engine as migrated_engine

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "gas_flow_kinds_20261130_01"
NIL = UUID(int=0)
UPLOADER = uuid4()

_GENERATION = text(
    """
    INSERT INTO ingestion_jobs (
        id, data_source_id, status, current_step, step_details, error_detail,
        failure_kind, completed_at, job_attempt, max_attempts, terminal_failure,
        available_at, lease_owner, lease_token, claimed_at, lease_expires_at, heartbeat_at,
        actor, created_at
    ) VALUES (
        :id, :source, :status, 'parse', CAST(:details AS jsonb), CAST(:error AS jsonb),
        :failure_kind, :completed_at, :attempt, :limit, :terminal,
        now() - make_interval(secs => :due_ago), :owner, :token, :claimed_at,
        :lease_expires_at, :claimed_at, 'migration-actor',
        now() - make_interval(secs => :age)
    )
    """
)

_RECEIPT = text(
    """
    INSERT INTO command_receipts (
        id, workspace_id, principal_id, principal_type, operation, idempotency_key,
        request_hash, status_code, result_kind, result_id
    ) VALUES (
        :id, :workspace, :principal, 'user', 'uploads.create', :key, :digest, 202,
        'ingestion_job', :result
    )
    """
)

_STORED = {
    "pending": {"status": "pending", "attempt": 1, "age": 50, "receipt": True},
    "running_at_limit": {"status": "running", "attempt": 5, "age": 40, "leased": True},
    "completed": {"status": "completed", "attempt": 1, "age": 30},
    "dead_letter": {
        "status": "dead_letter",
        "attempt": 1,
        "age": 20,
        "failure_kind": "permanent",
        "error": {"code": "source_file_missing", "step": "intake"},
    },
    "superseded": {"status": "superseded", "attempt": 1, "age": 15},
    "failed": {
        "status": "failed",
        "attempt": 1,
        "age": 12,
        "error": {"code": "no_columns_matched_metric_catalog", "step": "curate"},
    },
    "inline": {"status": "completed", "attempt": 0, "age": 10, "inline": True},
    "inline_running": {"status": "running", "attempt": 0, "age": 5, "inline": True},
    "expired_remap": {
        "status": "running",
        "attempt": 1,
        "limit": 1,
        "age": 4,
        "leased": True,
        "expired": True,
        "worker_kind": "remap_metric",
    },
    "expired_ingest": {
        "status": "running",
        "attempt": 2,
        "age": 3,
        "leased": True,
        "expired": True,
    },
}
_MOVED = {
    "pending": ("pending", None, "queued", 1, None),
    "running_at_limit": ("pending", "expired_lease", "queued", 4, None),
    "completed": ("completed", None, "succeeded", 1, None),
    "dead_letter": ("dead_letter", "permanent", "failed", 1, "source_file_missing"),
    "superseded": ("superseded", None, "succeeded", 1, None),
    "failed": ("failed", None, "failed", 1, "no_columns_matched_metric_catalog"),
}


def _seed(engine) -> dict[str, UUID]:
    seeded = {}
    with engine.begin() as connection:
        for name, stored in _STORED.items():
            run_id, source_id, job_id = uuid4(), uuid4(), uuid4()
            connection.execute(
                text(
                    "INSERT INTO runs (id, workspace_id, name, status)"
                    " VALUES (:id, :workspace, :name, 'draft')"
                ),
                {"id": run_id, "workspace": LEGACY_QUARANTINE_ID, "name": f"migrate {name}"},
            )
            connection.execute(
                text(
                    "INSERT INTO data_sources (id, workspace_id, run_id, source_type, source_name)"
                    " VALUES (:id, :workspace, :run, 'csv_upload', :name)"
                ),
                {"id": source_id, "workspace": LEGACY_QUARANTINE_ID, "run": run_id, "name": name},
            )
            worker = {
                "kind": stored.get("worker_kind", "ingest"),
                "file_path": f"/tmp/{name}.csv",
                "run_id": str(run_id),
                "timezone": "UTC",
                "workspace_id": str(LEGACY_QUARANTINE_ID),
            }
            terminal = stored["status"] in {"completed", "dead_letter", "failed", "superseded"}
            leased = stored.get("leased", False)
            # A lease that ran out a minute before the upgrade, or one still live.
            lease_from, lease_to = (
                ("now() - interval '2 minutes'", "now() - interval '1 minute'")
                if stored.get("expired")
                else ("now()", "now() + interval '1 minute'")
            )
            connection.execute(
                _GENERATION,
                {
                    "id": job_id,
                    "source": source_id,
                    "status": stored["status"],
                    "details": json.dumps({} if stored.get("inline") else {"worker": worker}),
                    "error": json.dumps(stored["error"]) if "error" in stored else None,
                    "failure_kind": stored.get("failure_kind"),
                    "completed_at": None
                    if not terminal
                    else connection.scalar(text("SELECT now()")),
                    "attempt": stored["attempt"],
                    "limit": stored.get("limit", 5),
                    "terminal": stored["status"] == "dead_letter",
                    "due_ago": stored["age"],
                    "owner": "migrating-worker" if leased else None,
                    "token": uuid4() if leased else None,
                    "claimed_at": (
                        connection.scalar(text(f"SELECT {lease_from}")) if leased else None
                    ),
                    "lease_expires_at": (
                        connection.scalar(text(f"SELECT {lease_to}")) if leased else None
                    ),
                    "age": stored["age"],
                },
            )
            if stored.get("receipt"):
                connection.execute(
                    _RECEIPT,
                    {
                        "id": uuid4(),
                        "workspace": LEGACY_QUARANTINE_ID,
                        "principal": UPLOADER,
                        "key": f"migrate-{name}",
                        "digest": "0" * 64,
                        "result": job_id,
                    },
                )
            seeded[name] = job_id
    return seeded


def test_each_queued_generation_moves_onto_a_job_its_status_maps_to(
    guarded_database, migrated_engine
):
    downgraded = _alembic(guarded_database, "downgrade", PREVIOUS_REVISION)
    assert downgraded.returncode == 0, downgraded.stderr
    seeded = _seed(migrated_engine)
    with migrated_engine.connect() as connection:
        due = dict(
            connection.execute(
                text("SELECT id, available_at FROM ingestion_jobs WHERE id = ANY(:ids)"),
                {"ids": list(seeded.values())},
            ).all()
        )

    upgraded = _alembic(guarded_database, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr
    checked = _alembic(guarded_database, "check")
    assert checked.returncode == 0, checked.stderr

    with migrated_engine.connect() as connection:
        rows = {
            row.id: row
            for row in connection.execute(
                text(
                    "SELECT g.id, g.status, g.failure_kind, j.state, j.attempt_count,"
                    " j.max_attempts, j.error_code, j.run_after, j.finished_at,"
                    " j.principal_id, j.principal_type, j.credential_kind, j.actor_name,"
                    " j.workspace_id, j.lease_token"
                    " FROM ingestion_jobs AS g LEFT JOIN jobs AS j ON j.id = g.id"
                    " WHERE g.id = ANY(:ids)"
                ),
                {"ids": list(seeded.values())},
            )
        }
    assert {
        name: (
            rows[job_id].status,
            rows[job_id].failure_kind,
            rows[job_id].state,
            rows[job_id].attempt_count,
            rows[job_id].error_code,
        )
        for name, job_id in seeded.items()
        if name in _MOVED
    } == _MOVED
    inline = rows[seeded["inline"]]
    assert (inline.status, inline.state) == ("completed", None)
    inline_running = rows[seeded["inline_running"]]
    assert (inline_running.status, inline_running.state) == ("running", None)
    for name in _MOVED:
        row = rows[seeded[name]]
        assert row.max_attempts == 5
        assert row.run_after == due[seeded[name]]
        assert (row.finished_at is None) == (row.state == "queued")
        assert row.lease_token is None
        assert (row.principal_id, row.principal_type, row.credential_kind) == (
            (UPLOADER, "user", "development")
            if _STORED[name].get("receipt")
            else (NIL, "service", "development")
        )
        assert (row.actor_name, row.workspace_id) == ("migration-actor", LEGACY_QUARANTINE_ID)

    with Session(migrated_engine) as db:
        claimed = [job_queue.claim(db, INGESTION_KIND, owner="after-migration") for _ in range(3)]
        db.commit()
    assert [claim.job_id if claim else None for claim in claimed] == [
        seeded["pending"],
        seeded["running_at_limit"],
        None,
    ]
    with migrated_engine.connect() as connection:
        assert connection.execute(
            text(
                "SELECT g.status, j.state FROM ingestion_jobs AS g JOIN jobs AS j ON j.id = g.id"
                " WHERE g.id = :id"
            ),
            {"id": seeded["running_at_limit"]},
        ).one() == ("pending", "running")

    refused, _ = _refused(
        migrated_engine,
        "UPDATE ingestion_jobs SET status = 'superseded' WHERE id = :id",
        {"id": seeded["running_at_limit"]},
    )
    assert refused == "23514"
    refused, _ = _refused(
        migrated_engine,
        "UPDATE ingestion_jobs SET status = 'running' WHERE id = :id",
        {"id": seeded["pending"]},
    )
    assert refused == "23514"


def test_a_lease_that_ran_out_before_the_upgrade_is_reaped_as_any_lapsed_lease(
    guarded_database, migrated_engine
):
    downgraded = _alembic(guarded_database, "downgrade", PREVIOUS_REVISION)
    assert downgraded.returncode == 0, downgraded.stderr
    seeded = _seed(migrated_engine)
    upgraded = _alembic(guarded_database, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr
    remap, ingest = seeded["expired_remap"], seeded["expired_ingest"]
    with migrated_engine.connect() as connection:
        held = {
            row.id: tuple(row)[1:]
            for row in connection.execute(
                text(
                    "SELECT g.id, g.status, j.state, j.attempt_count, j.lease_owner"
                    " FROM ingestion_jobs AS g JOIN jobs AS j ON j.id = g.id"
                    " WHERE g.id IN (:remap, :ingest)"
                ),
                {"remap": remap, "ingest": ingest},
            )
        }
    assert held == {
        remap: ("pending", "running", 1, "migrating-worker"),
        ingest: ("pending", "running", 2, "migrating-worker"),
    }

    with Session(migrated_engine) as db:
        assert job_queue.reap(db) == 2
        db.commit()

    with migrated_engine.connect() as connection:
        reaped = {
            row.id: tuple(row)[1:]
            for row in connection.execute(
                text(
                    "SELECT g.id, g.status, g.failure_kind, g.error_detail->>'code',"
                    " j.state, j.attempt_count, j.error_code"
                    " FROM ingestion_jobs AS g JOIN jobs AS j ON j.id = g.id"
                    " WHERE g.id IN (:remap, :ingest)"
                ),
                {"remap": remap, "ingest": ingest},
            )
        }
    assert reaped == {
        remap: ("dead_letter", "exhausted", "attempt_lease_expired", "failed", 1, "lease_expired"),
        ingest: ("pending", "expired_lease", None, "queued", 2, None),
    }


def test_a_pending_generation_keeps_its_job(guarded_database, migrated_engine):
    downgraded = _alembic(guarded_database, "downgrade", PREVIOUS_REVISION)
    assert downgraded.returncode == 0, downgraded.stderr
    seeded = _seed(migrated_engine)
    upgraded = _alembic(guarded_database, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr

    refused, _ = _refused(
        migrated_engine, "DELETE FROM jobs WHERE id = :id", {"id": seeded["pending"]}
    )
    assert refused == "23514"
    with migrated_engine.begin() as connection:
        connection.execute(text("DELETE FROM jobs WHERE id = :id"), {"id": seeded["dead_letter"]})
        connection.execute(
            text("DELETE FROM ingestion_jobs WHERE id = :id"), {"id": seeded["pending"]}
        )
    with migrated_engine.connect() as connection:
        remaining = connection.scalars(
            text("SELECT id FROM jobs WHERE id = ANY(:ids)"),
            {"ids": [seeded["pending"], seeded["dead_letter"]]},
        ).all()
    assert remaining == []


def test_downgrade_refuses_while_ingestion_jobs_exist(guarded_database, migrated_engine):
    downgraded = _alembic(guarded_database, "downgrade", PREVIOUS_REVISION)
    assert downgraded.returncode == 0, downgraded.stderr
    _seed(migrated_engine)
    upgraded = _alembic(guarded_database, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr

    downgrade = _alembic(guarded_database, "downgrade", PREVIOUS_REVISION)
    assert downgrade.returncode != 0
    assert "ingestion jobs exist" in downgrade.stderr
