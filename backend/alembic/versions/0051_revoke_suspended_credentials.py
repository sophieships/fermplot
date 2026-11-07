"""Revoke every delegated credential whose holder's authority already ended.

Until 2026-11-06 losing a membership, an account or the workspace only suspended a
credential, and restoring that authority revived it. Writers now revoke in the same
transaction that ends the authority; this revision applies the same rule to the
credentials already suspended, so none can revive. Each revocation records its reason
and writes the workspace-scoped audit row a writer would. Nothing else is touched.

Downgrade keeps the revocations: a revoked credential is sealed by its trigger, and the
previous schema holds revoked rows unchanged.

Revision ID: revoke_suspended_20261106_01
Revises: ph_au_units_20261027_01
Create Date: 2026-11-06
"""

import json

import sqlalchemy as sa
from alembic import op

revision = "revoke_suspended_20261106_01"
down_revision = "ph_au_units_20261027_01"
branch_labels = None
depends_on = None

ACTOR = "migration revoke_suspended_20261106_01"

_SUSPENDED = sa.text(
    """
    SELECT c.id, c.workspace_id, c.fingerprint, c.name, c.role_ceiling, c.resource_mode,
           c.expires_at, c.expires_at <= now() AS expired,
           CASE
               WHEN w.status <> 'active' THEN 'workspace_' || w.status
               WHEN u.is_active IS NOT TRUE THEN 'user_deactivated'
               ELSE 'membership_revoked'
           END AS reason,
           ARRAY(
               SELECT s.scope FROM delegated_credential_scopes AS s
               WHERE s.credential_id = c.id ORDER BY s.scope
           ) AS scopes,
           (
               SELECT count(*) FROM delegated_credential_runs AS r
               WHERE r.credential_id = c.id
           ) AS run_count
    FROM delegated_credentials AS c
    JOIN workspaces AS w ON w.id = c.workspace_id
    JOIN users AS u ON u.id = c.user_id
    LEFT JOIN workspace_memberships AS m
        ON m.workspace_id = c.workspace_id AND m.user_id = c.user_id
    WHERE c.revoked_at IS NULL
      AND (w.status <> 'active' OR u.is_active IS NOT TRUE OR m.is_active IS NOT TRUE)
    ORDER BY c.id
    FOR UPDATE OF c
    """
)
_REVOKE = sa.text(
    "UPDATE delegated_credentials SET revoked_at = now(), revoked_reason = :reason"
    " WHERE id = :id"
)
_AUDIT = sa.text(
    """
    INSERT INTO audit_logs (
        actor, action, target_type, target_id, before_json, after_json, workspace_id
    ) VALUES (
        :actor, 'update', 'delegated_credential', :target_id,
        CAST(:before AS jsonb), CAST(:after AS jsonb), :workspace_id
    )
    """
)


def _snapshot(row, status: str) -> dict:
    return {
        "fingerprint": row.fingerprint,
        "name": row.name,
        "role_ceiling": row.role_ceiling,
        "resource_mode": row.resource_mode,
        "scopes": list(row.scopes),
        "run_count": row.run_count,
        "status": status,
        "expires_at": row.expires_at.isoformat(),
    }


def upgrade() -> None:
    """Revoke each suspended credential and audit it as the writers do."""
    connection = op.get_bind()
    for row in connection.execute(_SUSPENDED).all():
        connection.execute(_REVOKE, {"id": row.id, "reason": row.reason})
        connection.execute(
            _AUDIT,
            {
                "actor": ACTOR,
                "target_id": str(row.id),
                "before": json.dumps(_snapshot(row, "expired" if row.expired else "active")),
                "after": json.dumps(
                    {**_snapshot(row, "revoked"), "revoked_reason": row.reason}
                ),
                "workspace_id": row.workspace_id,
            },
        )


def downgrade() -> None:
    """Keep the revocations; a revoked credential takes no further write."""
