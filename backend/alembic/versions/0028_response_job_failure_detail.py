"""Record why a response job failed, beside the closed code that says it did.

Revision ID: job_failure_detail_20260906_01
Revises: preview_delivery_20260906_01
Create Date: 2026-09-06

``failure_code`` is a closed vocabulary, so a whole class of refusals arrives as
``storage_refused`` with nothing an operator can act on. The new column carries the
originating refusal and its figures. It is bounded, present only on a failed job, and
holds no scientific content.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "job_failure_detail_20260906_01"
down_revision = "preview_delivery_20260906_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add the bounded failure detail; existing failed rows keep a null detail."""
    op.add_column("response_jobs", sa.Column("failure_detail", JSONB, nullable=True))
    op.create_check_constraint(
        "chk_response_jobs_failure_detail",
        "response_jobs",
        "failure_detail IS NULL OR (failure_code IS NOT NULL "
        "AND jsonb_typeof(failure_detail) = 'object' "
        "AND octet_length(failure_detail::text) <= 4096)",
    )


def downgrade() -> None:
    """Drop the detail; the closed failure code it explains is unaffected."""
    op.drop_constraint("chk_response_jobs_failure_detail", "response_jobs", type_="check")
    op.drop_column("response_jobs", "failure_detail")
