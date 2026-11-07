"""Find unreleased contained attempts claimed under another boot or PID namespace.

The live runtime's watchdog recovers only attempts claimed in its own boot and PID
namespace, so an attempt claimed under any other identity has no owner.
"""

from __future__ import annotations

from uuid import UUID

import psycopg

FAMILIES = (
    ("response", "response_job_attempts", "job_id", "TRUE"),
    ("preview", "scientific_preview_attempts", "admission_id", "claimed_at IS NOT NULL"),
    ("artifact", "artifact_materialization_attempts", "request_id", "TRUE"),
)


def stranded_attempts(
    cursor: psycopg.Cursor, *, boot_id: UUID, pid_namespace_inode: int
) -> list[dict[str, object]]:
    """List unreleased attempts whose boot or PID namespace differs from the given identity."""
    attempts: list[dict[str, object]] = []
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
    return attempts
