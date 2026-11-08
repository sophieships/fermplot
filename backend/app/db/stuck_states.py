"""Report rows past their deadline and rows whose owner is absent, for every declared machine.

Contained attempts are compared with the live runtime's boot and PID namespace. Run this
inside the runtime container so the local identity is the runtime's, or pass both
identity options. It reads in a read-only transaction and writes nothing. For each other
PID namespace on the live boot, and each other boot, it prints the host command that
releases its attempts.
"""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from uuid import UUID

import psycopg
from psycopg import sql
from sqlalchemy import ColumnElement
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine import make_url

from app.core.attempt_policies import FAMILY_POLICIES, watchdog_pass
from app.core.ingestion_status import INGESTION_ACTIVE
from app.db.corpus.workspace_lock import workspace_lock_key
from app.db.operator_read import bounded_read_cursor
from app.db.stranded_attempts import FAMILIES, stranded_attempts
from app.models.domain import IngestionJob, ResponseJobAttempt, ScientificPreviewAttempt
from app.services.attempt_state import occupies_slot
from app.services.report_exports import WORKER_FRESH_SECONDS
from app.services.reservation_sweep import reservation_deadline
from app.services.scientific_admission import ACTIVE_LIMIT_PER_WORKSPACE, EXPIRY_SWEEP_AGE


@dataclass(frozen=True)
class LiveRuntime:
    """The boot and PID namespace whose watchdog owns contained attempts."""

    boot_id: UUID
    pid_namespace_inode: int


_INGESTION = FAMILY_POLICIES["ingestion"]
_LEASED_BOUND = "least(lease_expires_at, wall_deadline_at)"
_SCREENING = FAMILY_POLICIES["screening"]
_EXPORT = FAMILY_POLICIES["export"]
CLAIM_DEADLINES = {
    family: timedelta(
        seconds=FAMILY_POLICIES[family].wall_deadline_seconds
        + FAMILY_POLICIES[family].lease_seconds
    )
    for family in ("response", "artifact", "export")
}
RELEASE_COMMAND = (
    'sudo env "PATH=$PATH" "DATABASE_URL=$DATABASE_URL" '
    "make release-stranded-attempts RELEASE_ARGS='{option} {value}'"
)

type Finder = Callable[[psycopg.Cursor, LiveRuntime], list[dict[str, object]]]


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


def _storage_reservations(cursor: psycopg.Cursor, _live: LiveRuntime) -> list[dict[str, object]]:
    cursor.execute(
        """
        SELECT id, purpose, workspace_id, request_id, attempt_id, byte_ceiling,
               remaining_bytes, created_at
        FROM scientific_storage_reservations
        WHERE state = 'active' AND created_at < now() - %(deadline)s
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


def _contained_attempts(cursor: psycopg.Cursor, live: LiveRuntime) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = [
        {"stuck": "owner_absent", **attempt}
        for attempt in stranded_attempts(
            cursor, boot_id=live.boot_id, pid_namespace_inode=live.pid_namespace_inode
        )
    ]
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
              AND host_boot_id = %(boot)s AND pid_namespace_inode = %(inode)s
              AND {bound} < now() - %(grace)s
            ORDER BY claimed_at, id
            """,
            {
                "family": family, "boot": live.boot_id, "inode": live.pid_namespace_inode,
                "grace": watchdog_pass(),
            },
        )
        rows.extend(_records(cursor))
    return rows


def _corpus_loads(cursor: psycopg.Cursor, _live: LiveRuntime) -> list[dict[str, object]]:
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


def _ingestion_jobs(cursor: psycopg.Cursor, _live: LiveRuntime) -> list[dict[str, object]]:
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


def _uploaded_files(cursor: psycopg.Cursor, _live: LiveRuntime) -> list[dict[str, object]]:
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
    absent: str = "FALSE", claimable: str = "TRUE",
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
        WHERE ({absent})
           OR (r.queued_since < now() - %(grace)s AND {claimable}
               AND NOT EXISTS (
                   SELECT 1 FROM {attempts} AS c WHERE c.claimed_at > now() - %(grace)s
               ))
        ORDER BY r.queued_since, r.id
        """,
        {
            "grace": CLAIM_DEADLINES[family],
            "ceiling": FAMILY_POLICIES[family].max_attempts,
            "slots": ACTIVE_LIMIT_PER_WORKSPACE,
            "fresh": timedelta(seconds=WORKER_FRESH_SECONDS),
        },
    )
    return _records(cursor)


def _response_jobs(cursor: psycopg.Cursor, _live: LiveRuntime) -> list[dict[str, object]]:
    return _queued(
        cursor, "response", "response_jobs", "response_job_attempts", "job_id",
        claimable=f"""r.cancel_requested_at IS NULL AND (
            SELECT count(*) FROM response_job_attempts
            WHERE response_job_attempts.workspace_id = r.workspace_id
              AND {_compiled(occupies_slot(ResponseJobAttempt))}
        ) < %(slots)s""",
    )


def _artifact_requests(cursor: psycopg.Cursor, _live: LiveRuntime) -> list[dict[str, object]]:
    return _queued(
        cursor, "artifact", "artifact_materialization_requests",
        "artifact_materialization_attempts", "request_id",
        absent="r.cancel_requested_at IS NULL AND r.attempt_count >= %(ceiling)s",
        claimable="r.cancel_requested_at IS NULL",
    )


def _report_exports(cursor: psycopg.Cursor, _live: LiveRuntime) -> list[dict[str, object]]:
    queued = _queued(
        cursor, "export", "report_export_requests", "report_export_attempts", "request_id",
        absent="""r.attempt_count >= %(ceiling)s OR NOT EXISTS (
            SELECT 1 FROM report_export_workers AS w
            WHERE w.renderer_profile = r.renderer_profile AND w.heartbeat_at > now() - %(fresh)s
        )""",
    )
    cursor.execute(
        """
        SELECT 'past_deadline' AS stuck, r.id AS request_id, r.workspace_id, r.attempt_count,
               a.id AS attempt_id, a.lease_expires_at AS deadline
        FROM report_export_requests AS r
        JOIN report_export_attempts AS a
          ON a.request_id = r.id AND a.attempt_number = r.attempt_count
        WHERE r.state = 'running' AND a.finished_at IS NULL
          AND a.lease_expires_at < now() - %(grace)s
        ORDER BY a.lease_expires_at, r.id
        """,
        {"grace": timedelta(seconds=_EXPORT.lease_seconds)},
    )
    return queued + _records(cursor)


def _screening_batches(cursor: psycopg.Cursor, _live: LiveRuntime) -> list[dict[str, object]]:
    cursor.execute(
        """
        SELECT CASE WHEN b.state = 'running' AND a.id IS NULL THEN 'owner_absent'
                    ELSE 'past_deadline' END AS stuck,
               b.id AS batch_id, b.workspace_id, b.state,
               CASE WHEN b.state = 'queued' THEN b.available_at ELSE a.lease_expires_at END
                   AS deadline
        FROM screening_import_batches AS b
        LEFT JOIN screening_import_attempts AS a
          ON a.batch_id = b.id AND a.receipt_id = b.receipt_id AND a.released_at IS NULL
        WHERE (b.state = 'queued' AND b.available_at < now() - %(grace)s)
           OR (b.state = 'running'
               AND (a.id IS NULL OR a.lease_expires_at < now() - %(grace)s))
        ORDER BY b.created_at, b.id
        """,
        {"grace": timedelta(seconds=_SCREENING.lease_seconds)},
    )
    return _records(cursor)


def _preparation_admissions(
    cursor: psycopg.Cursor, _live: LiveRuntime
) -> list[dict[str, object]]:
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
              SELECT 1 FROM artifact_materialization_attempts AS m WHERE m.admission_id = p.id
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
    ("artifact_request", _artifact_requests),
    ("report_export", _report_exports),
    ("screening_batch", _screening_batches),
    ("preparation_admission", _preparation_admissions),
)


def stuck_states(database_url: str, live: LiveRuntime) -> dict[str, object]:
    """List every declared machine's stuck rows in one read-only transaction."""
    dsn = make_url(database_url).set(drivername="postgresql").render_as_string(
        hide_password=False
    )
    rows: list[dict[str, object]] = []
    counts: dict[str, int] = {}
    with bounded_read_cursor(dsn) as cursor:
        for machine, find in MACHINES:
            found = find(cursor, live)
            counts[machine] = len(found)
            rows.extend({"machine": machine, **row} for row in found)
    stranded = [row for row in rows if row["machine"] == "contained_attempt"]
    targets = sorted(
        {("--pid-namespace-inode", str(row["pid_namespace_inode"]))
         for row in stranded if row.get("differs") == "pid_namespace"}
    ) + sorted(
        {("--host-boot-id", row["host_boot_id"])
         for row in stranded if row.get("differs") == "boot"}
    )
    return {
        "release_commands": [
            RELEASE_COMMAND.format(option=option, value=value) for option, value in targets
        ],
        "live": {
            "host_boot_id": str(live.boot_id),
            "pid_namespace_inode": live.pid_namespace_inode,
        },
        "counts": counts,
        "rows": rows,
    }


def main() -> int:
    """Print the stuck-state report as JSON."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--boot-id", type=UUID, help="live runtime boot id (default: local)")
    parser.add_argument(
        "--pid-namespace-inode", type=int, help="live runtime PID namespace (default: local)"
    )
    args = parser.parse_args()
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        parser.error("DATABASE_URL is required")
    if (args.boot_id is None) != (args.pid_namespace_inode is None):
        parser.error("--boot-id and --pid-namespace-inode are given together or not at all")
    if args.boot_id is None:
        try:
            live = LiveRuntime(
                UUID(Path("/proc/sys/kernel/random/boot_id").read_text().strip()),
                os.stat("/proc/self/ns/pid").st_ino,
            )
        except OSError as exc:
            parser.error(f"cannot read the local identity ({exc}); pass both identity options")
    else:
        live = LiveRuntime(args.boot_id, args.pid_namespace_inode)
    print(json.dumps(stuck_states(database_url, live), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
