"""Add immutable analysis convention versions and seed the initial values.

Existing data stays intact. Alpha needs no corpus reload.
Downgrade removes the seed and refuses to discard any later versions.

Revision ID: analysis_conventions_20261205_01
Revises: sample_corrections_20261205_01
Create Date: 2026-12-05
"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "analysis_conventions_20261205_01"
down_revision = "sample_corrections_20261205_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create and seed the analysis convention history."""
    # Alembic can list revision heads without importing the application.
    from app.core.digests import ARTIFACT_V1, canonical_bytes, sha256_hex

    versions = op.create_table(
        "analysis_convention_versions",
        sa.Column("id", sa.Uuid(), server_default=sa.text("uuid_generate_v4()"), primary_key=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("document", JSONB(), nullable=False),
        sa.Column("document_digest", sa.String(64), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("actor_name", sa.String(255), nullable=False),
        sa.Column("audit_log_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.UniqueConstraint("version", name="uq_analysis_convention_versions_version"),
        sa.CheckConstraint("version >= 1", name="chk_analysis_convention_versions_positive"),
    )
    op.execute("""
        CREATE TRIGGER trg_analysis_convention_versions_immutable
        BEFORE UPDATE OR DELETE ON public.analysis_convention_versions
        FOR EACH ROW EXECUTE FUNCTION public.fermplot_refuse_update();
    """)
    document = canonical_bytes(
        {"schema_version": 1, "confidence_level": 0.95, "power": 0.80}, ARTIFACT_V1
    )
    op.execute(
        versions.insert().values(
            version=1,
            document=sa.cast(sa.literal(document.decode("utf-8")), JSONB),
            document_digest=sha256_hex(document),
            reason="Initial conventions: the values fermPlot used before conventions were stored.",
            actor_name="system",
        )
    )


def downgrade() -> None:
    """Remove the seeded table only before another version exists."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE analysis_convention_versions IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("SELECT 1 FROM analysis_convention_versions WHERE version > 1 LIMIT 1")):
        raise RuntimeError("Analysis convention history requires a backup to downgrade")
    op.drop_table("analysis_convention_versions")
