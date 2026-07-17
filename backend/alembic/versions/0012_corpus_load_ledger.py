"""Add workspace-owned synthetic corpus load ledgers.

Revision ID: 0012_corpus_load_ledger
Revises: 0011_run_discovery_indexes
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0012_corpus_load_ledger"
down_revision = "0011_run_discovery_indexes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create corpus load ledgers and stable run-key uniqueness."""
    op.create_table(
        "corpus_loads",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("uuid_generate_v4()"),
            nullable=False,
        ),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("corpus_name", sa.String(length=255), nullable=False),
        sa.Column("corpus_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("manifest_schema_version", sa.Integer(), nullable=False),
        sa.Column("generator_revision", sa.String(length=100), nullable=False),
        sa.Column("expected_run_count", sa.Integer(), nullable=False),
        sa.Column("expected_measurement_count", sa.BigInteger(), nullable=True),
        sa.Column("actor_label", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="pending", nullable=False),
        sa.Column("created_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("adopted_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("failed_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("completed_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending','running','completed','failed')",
            name="chk_corpus_loads_status",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="corpus_loads_workspace_id_fkey",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "workspace_id", name="uq_corpus_loads_id_workspace"),
        sa.UniqueConstraint(
            "workspace_id",
            "corpus_name",
            name="uq_corpus_loads_workspace_name",
        ),
    )
    op.create_index(
        "idx_corpus_loads_workspace_created",
        "corpus_loads",
        ["workspace_id", "created_at"],
    )
    op.create_table(
        "corpus_load_items",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("uuid_generate_v4()"),
            nullable=False,
        ),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("corpus_load_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("corpus_run_key", sa.String(length=255), nullable=False),
        sa.Column("entry_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("csv_sha256", sa.String(length=64), nullable=False),
        sa.Column("truth_sha256", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="pending", nullable=False),
        sa.Column("disposition", sa.String(length=20), nullable=True),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("completed_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('pending','running','completed','failed')",
            name="chk_corpus_load_items_status",
        ),
        sa.CheckConstraint(
            "disposition IS NULL OR disposition IN ('created','adopted')",
            name="chk_corpus_load_items_disposition",
        ),
        sa.ForeignKeyConstraint(
            ["corpus_load_id", "workspace_id"],
            ["corpus_loads.id", "corpus_loads.workspace_id"],
            name="corpus_load_items_load_id_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="corpus_load_items_workspace_id_fkey",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "workspace_id", name="uq_corpus_load_items_id_workspace"),
        sa.UniqueConstraint(
            "corpus_load_id",
            "corpus_run_key",
            name="uq_corpus_load_items_load_key",
        ),
    )
    op.create_index(
        "idx_corpus_load_items_workspace_status",
        "corpus_load_items",
        ["workspace_id", "status"],
    )
    op.execute(
        """
        ALTER TABLE public.corpus_load_items
        ADD CONSTRAINT corpus_load_items_run_id_fkey
        FOREIGN KEY (run_id, workspace_id)
        REFERENCES public.runs (id, workspace_id)
        ON DELETE SET NULL (run_id);
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_runs_workspace_corpus_run_key
        ON public.runs (workspace_id, (metadata ->> 'corpus_run_key'))
        WHERE metadata ? 'corpus_run_key'
          AND length(metadata ->> 'corpus_run_key') > 0;
        """
    )
    op.execute(
        """
        CREATE TABLE public.corpus_metric_activation_changes (
            measurement_type_id uuid PRIMARY KEY
                REFERENCES public.measurement_types(id) ON DELETE CASCADE
        );

        INSERT INTO public.corpus_metric_activation_changes (measurement_type_id)
        SELECT id
        FROM public.measurement_types
        WHERE code IN (
            'ph_online',
            'do_percent',
            'temperature_c',
            'agitation_rpm',
            'product_titer'
        )
          AND is_active = true;

        UPDATE public.measurement_types
        SET is_active = false
        WHERE code IN (
            'ph_online',
            'do_percent',
            'temperature_c',
            'agitation_rpm',
            'product_titer'
        )
          AND is_active = true;
        """
    )


def downgrade() -> None:
    """Drop corpus load ledgers and stable run-key uniqueness."""
    op.execute(
        """
        UPDATE public.measurement_types
        SET is_active = true
        WHERE id IN (
            SELECT measurement_type_id
            FROM public.corpus_metric_activation_changes
        );

        DROP TABLE public.corpus_metric_activation_changes;
        """
    )
    op.drop_index("uq_runs_workspace_corpus_run_key", table_name="runs")
    op.drop_index(
        "idx_corpus_load_items_workspace_status",
        table_name="corpus_load_items",
    )
    op.drop_table("corpus_load_items")
    op.drop_index("idx_corpus_loads_workspace_created", table_name="corpus_loads")
    op.drop_table("corpus_loads")
