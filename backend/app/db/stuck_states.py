"""Report rows past their deadline and rows whose owner is absent, for every declared machine.

It reads in a read-only transaction and writes nothing.
"""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Callable
from datetime import datetime, timedelta
from uuid import UUID

import psycopg
from psycopg import sql
from sqlalchemy import ColumnElement
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine import make_url

from app.core.attempt_policies import FAMILY_POLICIES, FamilyPolicy, watchdog_pass
from app.core.ingestion_status import INGESTION_ACTIVE
from app.db.corpus.workspace_lock import workspace_lock_key
from app.db.operator_read import bounded_read_cursor
from app.models.domain import IngestionJob, ResponseJobAttempt, ScientificPreviewAttempt
from app.services.attempt_state import occupies_slot
from app.services.reservation_sweep import reservation_deadline
from app.services.scientific_admission import ACTIVE_LIMIT_PER_WORKSPACE, EXPIRY_SWEEP_AGE


_INGESTION = FAMILY_POLICIES["ingestion"]
_LEASED_BOUND = "least(lease_expires_at, wall_deadline_at)"


def _claim_window(policy: FamilyPolicy) -> timedelta:
    return timedelta(seconds=(policy.wall_deadline_seconds or 0) + (policy.lease_seconds or 0))


CLAIM_DEADLINES = {
    "response": _claim_window(FAMILY_POLICIES["response"]),
    "job": max(
        _claim_window(policy) for policy in FAMILY_POLICIES.values() if policy.lease_seconds
    ),
}
FAMILIES = (
    ("response", "response_job_attempts", "job_id", "TRUE"),
    ("preview", "scientific_preview_attempts", "admission_id", "claimed_at IS NOT NULL"),
)

type Finder = Callable[[psycopg.Cursor], list[dict[str, object]]]


def _compiled(clause: ColumnElement[bool]) -> str:
    return str(
        clause.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    )


def _plain(value: object) -> object:
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _records(cursor: psycopg.Cursor) -> list[dict[str, object]]:
    names = [column.name for column in cursor.description]
    return [
        {name: _plain(value) for name, value in zip(names, row, strict=True)}
        for row in cursor.fetchall()
    ]


def _storage_reservations(cursor: psycopg.Cursor) -> list[dict[str, object]]:
    cursor.execute(
        """
        SELECT id, purpose, workspace_id, request_id, attempt_id, byte_ceiling,
               remaining_bytes, created_at
        FROM scientific_storage_reservations AS reservation
        WHERE state = 'active' AND created_at < now() - %(deadline)s
          AND NOT EXISTS (
              SELECT 1 FROM staged_source_files AS staged
              WHERE staged.reservation_id = reservation.id
                AND staged.expires_at > now() - %(deadline)s
          )
        ORDER BY created_at, id
        """,
        {"deadline": reservation_deadline()},
    )
    return [
        {
            "stuck": "past_deadline",
            "reservation_id": str(reservation_id),
            "purpose": purpose,
            "workspace_id": str(workspace_id),
            "request_id": str(request_id),
            "attempt_id": str(attempt_id),
            "byte_ceiling": ceiling,
            "remaining_bytes": remaining,
            "created_at": created_at.isoformat(),
        }
        for (
            reservation_id, purpose, workspace_id, request_id, attempt_id, ceiling,
            remaining, created_at,
        ) in cursor.fetchall()
    ]


def _contained_attempts(cursor: psycopg.Cursor) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for family, table, owner, claimed in FAMILIES:
        bound = "deadline_at" if family == "preview" else _LEASED_BOUND
        cursor.execute(
            f"""
            SELECT 'past_deadline' AS stuck, %(family)s AS family, id AS attempt_id,
                   {owner} AS owner_id, workspace_id, claimed_at, {bound} AS deadline,
                   finished_at, terminal_reason, exit_confirmed_at IS NOT NULL AS exit_confirmed,
                   backend_pid IS NOT NULL AS backend_registered
            FROM {table}
            WHERE released_at IS NULL AND {claimed}
              AND {bound} < now() - %(grace)s
            ORDER BY claimed_at, id
            """,
            {"family": family, "grace": watchdog_pass()},
        )
        rows.extend(_records(cursor))
    return rows


def _corpus_loads(cursor: psycopg.Cursor) -> list[dict[str, object]]:
    cursor.execute(
        """
        SELECT id, workspace_id, corpus_name, actor_label, updated_at
        FROM corpus_loads
        WHERE status = 'running'
        ORDER BY updated_at, id
        """
    )
    running = cursor.fetchall()
    if not running:
        return []
    cursor.execute(
        """
        SELECT (classid::bigint << 32) | objid::bigint
        FROM pg_locks
        WHERE locktype = 'advisory' AND objsubid = 1 AND granted
          AND database = (SELECT oid FROM pg_database WHERE datname = current_database())
        """
    )
    held = {key for (key,) in cursor.fetchall()}
    return [
        {
            "stuck": "owner_absent",
            "corpus_load_id": str(load_id),
            "workspace_id": str(workspace_id),
            "corpus_name": corpus_name,
            "actor_label": actor_label,
            "updated_at": updated_at.isoformat(),
        }
        for load_id, workspace_id, corpus_name, actor_label, updated_at in running
        if workspace_lock_key(workspace_id) not in held
    ]


def _ingestion_jobs(cursor: psycopg.Cursor) -> list[dict[str, object]]:
    exhausted = sql.SQL(_compiled(IngestionJob.attempts_exhausted()))
    cursor.execute(
        sql.SQL(
            """
        SELECT id, data_source_id, status,
               CASE
                   WHEN status = 'running' AND lease_expires_at IS NULL THEN 'owner_absent'
                   WHEN status = 'pending' AND (terminal_failure OR {exhausted})
                       THEN 'owner_absent'
                   ELSE 'past_deadline'
               END AS stuck,
               COALESCE(lease_expires_at, available_at) AS deadline
        FROM ingestion_jobs
        WHERE (status = 'running'
               AND (lease_expires_at IS NULL OR lease_expires_at < now() - %(grace)s))
           OR (status = 'pending'
               AND (terminal_failure OR {exhausted} OR available_at < now() - %(grace)s))
        ORDER BY created_at, id
        """
        ).format(exhausted=exhausted),
        {"grace": timedelta(seconds=_INGESTION.lease_seconds or 0)},
    )
    return [
        {
            "stuck": stuck,
            "job_id": str(job_id),
            "data_source_id": str(data_source_id),
            "status": status,
            "deadline": deadline.isoformat(),
        }
        for job_id, data_source_id, status, stuck, deadline in cursor.fetchall()
    ]


def _uploaded_files(cursor: psycopg.Cursor) -> list[dict[str, object]]:
    cursor.execute(
        """
        SELECT u.id, u.workspace_id, u.created_at
        FROM uploaded_files AS u
        WHERE u.status = 'processing'
          AND NOT EXISTS (
              SELECT 1
              FROM data_sources AS d
              JOIN ingestion_jobs AS j ON j.data_source_id = d.id
              WHERE d.uploaded_file_id = u.id AND j.status = ANY(%(active)s)
          )
        ORDER BY u.created_at, u.id
        """,
        {"active": sorted(INGESTION_ACTIVE.states)},
    )
    return [
        {
            "stuck": "owner_absent",
            "uploaded_file_id": str(file_id),
            "workspace_id": str(workspace_id),
            "created_at": created_at.isoformat() if created_at is not None else None,
        }
        for file_id, workspace_id, created_at in cursor.fetchall()
    ]


def _queued(
    cursor: psycopg.Cursor, family: str, requests: str, attempts: str, owner: str, *,
    claimable: str = "TRUE",
) -> list[dict[str, object]]:
    cursor.execute(
        f"""
        WITH queued AS (
            SELECT r.*, greatest(r.created_at, max(a.released_at)) AS queued_since
            FROM {requests} AS r
            LEFT JOIN {attempts} AS a ON a.{owner} = r.id
            WHERE r.state = 'queued'
            GROUP BY r.id
        )
        SELECT 'owner_absent' AS stuck, r.id AS {"job_id" if owner == "job_id" else "request_id"},
               r.workspace_id, r.attempt_count, r.queued_since
        FROM queued AS r
        WHERE r.queued_since < now() - %(grace)s AND {claimable}
          AND NOT EXISTS (
              SELECT 1 FROM {attempts} AS c WHERE c.claimed_at > now() - %(grace)s
          )
        ORDER BY r.queued_since, r.id
        """,
        {"grace": CLAIM_DEADLINES[family], "slots": ACTIVE_LIMIT_PER_WORKSPACE},
    )
    return _records(cursor)


def _response_jobs(cursor: psycopg.Cursor) -> list[dict[str, object]]:
    return _queued(
        cursor, "response", "response_jobs", "response_job_attempts", "job_id",
        claimable=f"""r.cancel_requested_at IS NULL AND (
            SELECT count(*) FROM response_job_attempts
            WHERE response_job_attempts.workspace_id = r.workspace_id
              AND {_compiled(occupies_slot(ResponseJobAttempt))}
        ) < %(slots)s""",
    )


def _jobs(cursor: psycopg.Cursor) -> list[dict[str, object]]:
    """Report queued jobs no worker claims, lapsed claims, and ended jobs with a backend."""
    cursor.execute(
        """
        SELECT CASE WHEN j.state = 'queued' THEN 'owner_absent' ELSE 'past_deadline' END AS stuck,
               j.id AS job_id, j.kind, j.workspace_id, j.state, j.attempt_count,
               CASE j.state WHEN 'queued' THEN j.run_after
                            WHEN 'running' THEN least(j.lease_expires_at, j.wall_deadline_at)
                            ELSE j.finished_at END AS deadline,
               j.backend_pid IS NOT NULL AS backend_registered
        FROM jobs AS j
        WHERE (j.state = 'queued' AND (
                   j.attempt_count >= j.max_attempts
                   OR (j.run_after < now() - %(claim)s AND NOT EXISTS (
                           SELECT 1 FROM jobs AS c
                           WHERE c.kind = j.kind AND (
                                 c.claimed_at > now() - %(claim)s
                                 OR (c.attempt_count > 0 AND c.finished_at > now() - %(claim)s))
                       ))))
           OR (j.state = 'running'
               AND least(j.lease_expires_at, j.wall_deadline_at) < now() - %(pass)s)
           OR (j.state NOT IN ('queued', 'running') AND j.backend_pid IS NOT NULL
               AND j.finished_at < now() - %(pass)s)
        ORDER BY j.enqueue_order
        """,
        {"claim": CLAIM_DEADLINES["job"], "pass": watchdog_pass()},
    )
    return _records(cursor)


def _preparation_admissions(cursor: psycopg.Cursor) -> list[dict[str, object]]:
    cursor.execute(
        f"""
        SELECT 'past_deadline' AS stuck, p.id AS admission_id, p.workspace_id, p.principal_id,
               p.expires_at AS deadline
        FROM scientific_preparation_admissions AS p
        WHERE p.expires_at < now() - %(grace)s
          AND NOT EXISTS (
              SELECT 1 FROM scientific_preview_attempts
              WHERE scientific_preview_attempts.admission_id = p.id
                AND {_compiled(occupies_slot(ScientificPreviewAttempt))}
          )
          AND NOT EXISTS (
              SELECT 1 FROM jobs AS j WHERE j.id = p.job_id AND j.backend_pid IS NOT NULL
          )
        ORDER BY p.expires_at, p.id
        """,
        {"grace": EXPIRY_SWEEP_AGE + watchdog_pass()},
    )
    return _records(cursor)


MACHINES: tuple[tuple[str, Finder], ...] = (
    ("storage_reservation", _storage_reservations),
    ("contained_attempt", _contained_attempts),
    ("corpus_load", _corpus_loads),
    ("ingestion_job", _ingestion_jobs),
    ("uploaded_file", _uploaded_files),
    ("response_job", _response_jobs),
    ("job", _jobs),
    ("preparation_admission", _preparation_admissions),
)


def stuck_states(database_url: str) -> dict[str, object]:
    """List every declared machine's stuck rows in one read-only transaction."""
    dsn = make_url(database_url).set(drivername="postgresql").render_as_string(
        hide_password=False
    )
    rows: list[dict[str, object]] = []
    counts: dict[str, int] = {}
    with bounded_read_cursor(dsn) as cursor:
        for machine, find in MACHINES:
            found = find(cursor)
            counts[machine] = len(found)
            rows.extend({"machine": machine, **row} for row in found)
    return {"counts": counts, "rows": rows}


def main() -> int:
    """Print the stuck-state report as JSON."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        parser.error("DATABASE_URL is required")
    print(json.dumps(stuck_states(database_url), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
