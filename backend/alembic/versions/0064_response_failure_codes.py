"""Close the response job failure codes.

``response_jobs.failure_code`` gains the CHECK its one writer already obeys: every code
is a ``ResponseFailureCode``. The CHECK is added ``NOT VALID`` and then validated, so the
validation scan takes only a share lock. A stored code outside the set blocks the upgrade.

Revision ID: response_failure_20261107_01
Revises: experiment_guard_20261107_01
Create Date: 2026-11-07
"""

from alembic import op

revision = "response_failure_20261107_01"
down_revision = "experiment_guard_20261107_01"
branch_labels = None
depends_on = None

_CHECK = "chk_response_jobs_failure_code"
_CODES = (
    "authority_revoked",
    "busy_contention",
    "cancelled",
    "capability_disabled",
    "catalogue_changed",
    "child_identity_mismatch",
    "child_start_failed",
    "deadline_exceeded",
    "dependencies_changed",
    "fence_missing",
    "implementation_changed",
    "internal_error",
    "lease_expired",
    "lease_lost",
    "plan_changed",
    "publication_fence_failed",
    "response_retired",
    "spec_version_stale",
    "sql_deadline_exceeded",
    "storage_refused",
    "supervisor_lost",
    "worker_stopped",
)


def upgrade() -> None:
    """Add the failure code CHECK and validate it against the stored rows."""
    members = ", ".join(f"'{code}'" for code in _CODES)
    op.execute(
        f"ALTER TABLE response_jobs ADD CONSTRAINT {_CHECK} "
        f"CHECK (failure_code IN ({members})) NOT VALID"
    )
    op.execute(f"ALTER TABLE response_jobs VALIDATE CONSTRAINT {_CHECK}")


def downgrade() -> None:
    """Drop the failure code CHECK."""
    op.drop_constraint(_CHECK, "response_jobs", type_="check")
