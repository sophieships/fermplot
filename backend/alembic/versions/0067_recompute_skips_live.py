"""Let a recompute batch queue fewer jobs than it selects, as a refresh batch may.

Revision ID: recompute_live_20261107_01
Revises: revocation_reasons_20261107_01
Create Date: 2026-11-07
"""

from alembic import op
from sqlalchemy import text

revision = "recompute_live_20261107_01"
down_revision = "revocation_reasons_20261107_01"
branch_labels = None
depends_on = None

_BOUNDS = (
    "cardinality(run_ids) BETWEEN 1 AND 512 "
    "AND cardinality(spec_version_ids) BETWEEN 1 AND 12 "
    "AND admission_kind IN ('recompute', 'refresh') "
    "AND job_count BETWEEN 0 AND 6144 "
    "AND job_count <= cardinality(run_ids) * cardinality(spec_version_ids)"
)


def _replace_selection(check: str) -> None:
    op.drop_constraint("chk_response_job_batches_selection", "response_job_batches", type_="check")
    op.create_check_constraint("chk_response_job_batches_selection", "response_job_batches", check)


def upgrade() -> None:
    """Drop the rule that a recompute batch queues every selected pair."""
    _replace_selection(_BOUNDS)


def downgrade() -> None:
    """Restore the rule, refusing while a recompute batch skipped a pair."""
    skipped = op.get_bind().execute(text(
        "SELECT count(*) FROM response_job_batches WHERE admission_kind = 'recompute' "
        "AND job_count < cardinality(run_ids) * cardinality(spec_version_ids)"
    )).scalar_one()
    if skipped:
        raise RuntimeError(f"Cannot downgrade: {skipped} recompute batches skipped a live pair")
    _replace_selection(
        f"{_BOUNDS} AND (admission_kind = 'refresh' OR "
        "job_count = cardinality(run_ids) * cardinality(spec_version_ids))"
    )
