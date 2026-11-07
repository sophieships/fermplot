"""Report unreleased contained attempts claimed under another boot or PID namespace.

The live runtime's watchdog recovers only attempts claimed in its own boot and PID
namespace. Run this inside the runtime container so the local identity is the runtime's,
or pass both identity options. It reads in a read-only transaction and writes nothing.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from uuid import UUID

from sqlalchemy.engine import make_url

from app.db.operator_read import bounded_read_cursor

FAMILIES = (
    ("response", "response_job_attempts", "job_id", "TRUE"),
    ("preview", "scientific_preview_attempts", "admission_id", "claimed_at IS NOT NULL"),
    ("artifact", "artifact_materialization_attempts", "request_id", "TRUE"),
)


def stranded_attempts(
    database_url: str, *, boot_id: UUID, pid_namespace_inode: int
) -> dict[str, object]:
    """List unreleased attempts whose boot or PID namespace differs from the given identity."""
    dsn = make_url(database_url).set(drivername="postgresql").render_as_string(
        hide_password=False
    )
    attempts: list[dict[str, object]] = []
    with bounded_read_cursor(dsn) as cursor:
        for family, table, owner, claimed in FAMILIES:
            cursor.execute(
                f"""
                SELECT id, {owner}, workspace_id, claimed_at, service_instance_id,
                       host_boot_id, pid_namespace_inode, host_boot_id <> %(boot)s,
                       finished_at, terminal_reason, cancel_requested_at,
                       exit_confirmed_at, backend_pid IS NOT NULL
                FROM {table}
                WHERE released_at IS NULL AND {claimed}
                  AND (host_boot_id <> %(boot)s OR pid_namespace_inode <> %(inode)s)
                ORDER BY claimed_at, id
                """,
                {"boot": boot_id, "inode": pid_namespace_inode},
            )
            attempts.extend(
                {
                    "family": family,
                    "attempt_id": str(attempt_id),
                    "owner_id": str(owner_id),
                    "workspace_id": str(workspace_id),
                    "claimed_at": claimed_at.isoformat(),
                    "service_instance_id": str(instance),
                    "host_boot_id": str(boot),
                    "pid_namespace_inode": inode,
                    "differs": "boot" if other_boot else "pid_namespace",
                    "finished_at": finished.isoformat() if finished else None,
                    "terminal_reason": reason,
                    "cancel_requested_at": cancelled.isoformat() if cancelled else None,
                    "exit_confirmed": exited is not None,
                    "backend_registered": backend,
                }
                for (
                    attempt_id, owner_id, workspace_id, claimed_at, instance, boot, inode,
                    other_boot, finished, reason, cancelled, exited, backend,
                ) in cursor.fetchall()
            )
    counts = {family: 0 for family, *_ in FAMILIES}
    for attempt in attempts:
        counts[attempt["family"]] += 1
    return {
        "live": {"host_boot_id": str(boot_id), "pid_namespace_inode": pid_namespace_inode},
        "counts": counts,
        "attempts": attempts,
    }


def main() -> int:
    """Print the stranded-attempt report as JSON."""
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
            boot = UUID(Path("/proc/sys/kernel/random/boot_id").read_text().strip())
            inode = os.stat("/proc/self/ns/pid").st_ino
        except OSError as exc:
            parser.error(f"cannot read the local identity ({exc}); pass both identity options")
    else:
        boot, inode = args.boot_id, args.pid_namespace_inode
    report = stranded_attempts(database_url, boot_id=boot, pid_namespace_inode=inode)
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
