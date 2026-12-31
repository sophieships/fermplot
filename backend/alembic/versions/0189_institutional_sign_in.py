"""Bind institutional identities to users and store single-use OIDC attempts.

Alpha needs no corpus reload. Downgrade refuses while identities are linked.
"""

import sqlalchemy as sa

from alembic import op

revision = "institutional_sign_in_20261231"
down_revision = "treatment_comparison_20261230"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "oidc_identities",
        sa.Column("issuer", sa.String(512), primary_key=True),
        sa.Column("subject", sa.String(255), primary_key=True),
        sa.Column(
            "user_id",
            sa.UUID(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
    )
    op.create_table(
        "oidc_attempts",
        sa.Column("digest", sa.String(64), primary_key=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False, index=True),
        sa.Column("nonce", sa.String(64), nullable=False),
        sa.Column("verifier", sa.String(64), nullable=False),
        sa.Column("link_session", sa.UUID(), sa.ForeignKey("user_sessions.id", ondelete="CASCADE")),
    )


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM oidc_identities)")):
        raise RuntimeError("Cannot remove linked institutional identities")
    op.drop_table("oidc_attempts")
    op.drop_table("oidc_identities")
