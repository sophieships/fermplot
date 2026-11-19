"""The response kind's lease, heartbeat and deadlines, and the bound its publication holds."""

from __future__ import annotations

from dataclasses import replace

from app.core.attempt_policies import FAMILY_POLICIES, FamilyPolicy
from app.core.env import env_float, env_int

PUBLICATION_BUDGET_MS = 60_000


def configured_policy() -> FamilyPolicy:
    """Return the response policy with the lease, heartbeat and deadlines the environment sets."""
    policy = FAMILY_POLICIES["response"]
    lease, heartbeat = policy.lease_seconds, policy.heartbeat_seconds
    sql, wall = policy.sql_deadline_seconds, policy.wall_deadline_seconds
    if lease is None or heartbeat is None or sql is None or wall is None:
        raise RuntimeError("The response policy needs a lease, a heartbeat and both deadlines")
    return replace(
        policy,
        lease_seconds=env_int(
            "RESPONSE_JOB_LEASE_SECONDS", default=lease, minimum=0, blank="default"
        ),
        heartbeat_seconds=env_float(
            "RESPONSE_HEARTBEAT_SECONDS", default=heartbeat, minimum=0, blank="default"
        ),
        sql_deadline_seconds=env_int(
            "RESPONSE_SQL_DEADLINE_SECONDS", default=sql, minimum=0, blank="default"
        ),
        wall_deadline_seconds=env_int(
            "RESPONSE_WALL_DEADLINE_SECONDS", default=wall, minimum=0, blank="default"
        ),
    )


def require_lease_outlasts_publication() -> None:
    """Refuse a lease that lapses while a publication holds the job row past one heartbeat.

    Raises:
        RuntimeError: When the lease is not longer than the publication lock bound plus
            one heartbeat interval.
    """
    policy = configured_policy()
    lease, heartbeat = policy.lease_seconds or 0, policy.heartbeat_seconds or 0
    publication = PUBLICATION_BUDGET_MS / 1000
    if not lease > publication + heartbeat:
        raise RuntimeError(
            f"RESPONSE_JOB_LEASE_SECONDS {lease} must be longer than the"
            f" {publication:g} s publication lock bound plus RESPONSE_HEARTBEAT_SECONDS"
            f" {heartbeat:g}"
        )
