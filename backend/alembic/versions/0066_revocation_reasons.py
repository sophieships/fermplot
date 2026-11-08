"""Close the revocation reason vocabularies of sessions and delegated credentials.

``user_sessions.revoked_reason`` and ``delegated_credentials.revoked_reason`` gain the
CHECKs their writers already obey. Each list holds every value a writer or a migration has
written: ``unrecorded`` from ``session_revocation_20261107_01`` and
``workspace_quarantined`` from ``revoke_suspended_20261106_01``. A stored reason outside
its list blocks the upgrade at ``VALIDATE``.

Revision ID: revocation_reasons_20261107_01
Revises: link_forward_20261107_01
Create Date: 2026-11-07
"""

from alembic import op

revision = "revocation_reasons_20261107_01"
down_revision = "link_forward_20261107_01"
branch_labels = None
depends_on = None

_REASONS = {
    ("user_sessions", "chk_user_sessions_revoked_reason"): (
        "logout",
        "reuse_detected",
        "password_changed",
        "deactivated",
        "lifetime_exceeded",
        "demo_unsafe",
        "unrecorded",
    ),
    ("delegated_credentials", "chk_delegated_credentials_revoked_reason"): (
        "revoked_by_holder",
        "revoked_by_workspace_admin",
        "revoked_by_platform_admin",
        "membership_revoked",
        "user_deactivated",
        "workspace_archived",
        "workspace_quarantined",
    ),
}


def upgrade() -> None:
    """Add each reason CHECK unvalidated, then validate it against the stored rows."""
    for (table, check), reasons in _REASONS.items():
        listed = ", ".join(f"'{reason}'" for reason in reasons)
        op.execute(
            f"ALTER TABLE {table} ADD CONSTRAINT {check} "
            f"CHECK (revoked_reason IN ({listed})) NOT VALID"
        )
        op.execute(f"ALTER TABLE {table} VALIDATE CONSTRAINT {check}")


def downgrade() -> None:
    """Drop both reason CHECKs."""
    for table, check in _REASONS:
        op.drop_constraint(check, table, type_="check")
