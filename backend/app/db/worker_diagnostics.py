"""Read-only signals for worker liveness and audit append contention."""

from __future__ import annotations

from typing import cast

from psycopg import Cursor
from psycopg.rows import TupleRow

from app.core.clock import utc_now

WORKER_APPLICATION_NAME = "fermplot-ingestion-worker"


def collect_worker_diagnostics(
    cursor: Cursor[TupleRow], *, warning_seconds: float
) -> dict[str, object]:
    """Collect lease, transaction and audit-wait signals without claiming jobs."""
    cursor.execute(
        """
        SELECT rolsuper OR pg_has_role(current_user, 'pg_read_all_stats', 'member')
        FROM pg_roles WHERE rolname = current_user
        """
    )
    full_activity_visibility = cast(tuple[bool], cursor.fetchone())[0]
    cursor.execute(
        """
        SELECT j.id::text, g.current_step, j.attempt_count, j.lease_owner,
               EXTRACT(EPOCH FROM clock_timestamp() - j.claimed_at)::double precision,
               j.lease_expires_at <= clock_timestamp(), j.lease_expires_at, j.claimed_at
        FROM jobs AS j
        JOIN ingestion_jobs AS g ON g.id = j.id
        WHERE j.kind = 'ingestion' AND j.state = 'running'
        ORDER BY j.claimed_at, j.id
        """
    )
    jobs = [
        {
            "job_id": job_id,
            "step": step,
            "attempt": attempt,
            "lease_owner": owner,
            "attempt_claimed_at": claimed.isoformat(),
            "attempt_age_seconds": age,
            "lease_expired": expired,
            "lease_expires_at": expires.isoformat(),
        }
        for job_id, step, attempt, owner, age, expired, expires, claimed in cursor.fetchall()
    ]
    cursor.execute(
        """
        SELECT pid, backend_start, xact_start, query_start, state,
               EXTRACT(EPOCH FROM clock_timestamp() - xact_start)::double precision,
               EXTRACT(EPOCH FROM clock_timestamp() - query_start)::double precision,
               wait_event_type, wait_event, pg_blocking_pids(pid)
        FROM pg_stat_activity
        WHERE datname = current_database() AND application_name = %s
          AND xact_start IS NOT NULL
        ORDER BY xact_start, pid
        """,
        (WORKER_APPLICATION_NAME,),
    )
    transactions = [
        {
            "pid": pid,
            "backend_started_at": backend_start.isoformat(),
            "transaction_started_at": xact_start.isoformat(),
            "query_started_at": query_start.isoformat() if query_start else None,
            "state": state,
            "transaction_age_seconds": age,
            "query_age_seconds": query_age,
            "over_warning_age": age >= warning_seconds,
            "wait_event_type": wait_type,
            "wait_event": wait,
            "blocking_pids": blockers,
        }
        for (
            pid,
            backend_start,
            xact_start,
            query_start,
            state,
            age,
            query_age,
            wait_type,
            wait,
            blockers,
        ) in cursor.fetchall()
    ]
    cursor.execute(
        """
        SELECT activity.pid, activity.application_name,
               EXTRACT(EPOCH FROM clock_timestamp() - activity.query_start)::double precision,
               pg_blocking_pids(activity.pid)
        FROM pg_stat_activity AS activity
        WHERE activity.datname = current_database()
          AND activity.wait_event_type = 'Lock'
          AND activity.pid <> pg_backend_pid()
          AND activity.query ~* '^\\s*INSERT\\s+INTO\\s+(public\\.)?"?audit_logs"?\\s'
        ORDER BY activity.query_start, activity.pid
        """
    )
    audit_waiters = [
        {
            "pid": pid,
            "application_name": application,
            "statement_age_seconds": age,
            "blocking_pids": blockers,
        }
        for pid, application, age, blockers in cursor.fetchall()
    ]
    return {
        "report_version": 2,
        "captured_at_utc": utc_now().isoformat(),
        "warning_seconds": warning_seconds,
        "full_activity_visibility": full_activity_visibility,
        "running_jobs": jobs,
        "worker_transactions": transactions,
        "audit_insert_waiters": audit_waiters,
        "signals": {
            "expired_running_jobs": sum(1 for job in jobs if job["lease_expired"]),
            "long_worker_transactions": sum(1 for tx in transactions if tx["over_warning_age"]),
            "blocked_audit_inserts": len(audit_waiters),
        },
        "redaction": {
            "connection_target_included": False,
            "credentials_included": False,
            "statement_text_included": False,
            "bound_values_included": False,
        },
    }
