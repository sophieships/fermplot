"""Report rows past their deadline and rows whose owner is absent, for every declared machine.

Contained attempts are compared with the live runtime's boot and PID namespace. Run this
inside the runtime container so the local identity is the runtime's, or pass both
identity options. It reads in a read-only transaction and writes nothing.
"""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

import psycopg
from sqlalchemy.engine import make_url

from app.db.corpus.workspace_lock import workspace_lock_key
from app.db.operator_read import bounded_read_cursor
from app.db.stranded_attempts import stranded_attempts
from app.services.reservation_sweep import reservation_deadline


@dataclass(frozen=True)
class LiveRuntime:
    """The boot and PID namespace whose watchdog owns contained attempts."""

    boot_id: UUID
    pid_namespace_inode: int


type Finder = Callable[[psycopg.Cursor, LiveRuntime], list[dict[str, object]]]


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
    return [
        {"stuck": "owner_absent", **attempt}
        for attempt in stranded_attempts(
            cursor, boot_id=live.boot_id, pid_namespace_inode=live.pid_namespace_inode
        )
    ]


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


MACHINES: tuple[tuple[str, Finder], ...] = (
    ("storage_reservation", _storage_reservations),
    ("contained_attempt", _contained_attempts),
    ("corpus_load", _corpus_loads),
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
    return {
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
