"""Link runs to their seed sources. Alpha needs no corpus reload.

Revision ID: seed_links_20261231
Revises: institutional_sign_in_20261231
"""

import sqlalchemy as sa

from alembic import op

revision = "seed_links_20261231"
down_revision = "institutional_sign_in_20261231"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "seed_links",
        sa.Column("id", sa.UUID, primary_key=True),
        sa.Column("workspace_id", sa.UUID, nullable=False),
        sa.Column("run_id", sa.UUID, nullable=False),
        sa.Column("source_run_id", sa.UUID),
        sa.Column("bank", sa.String(200)),
        sa.Column("lot", sa.String(200)),
        sa.Column("passage", sa.Integer),
        sa.Column("transferred_at", sa.DateTime(timezone=True)),
        sa.Column("volume_ml", sa.Float),
        *(
            sa.ForeignKeyConstraint(
                [column, "workspace_id"],
                ["runs.id", "runs.workspace_id"],
                name=f"seed_links_{column}_fkey",
                ondelete="CASCADE",
            )
            for column in ("run_id", "source_run_id")
        ),
        sa.CheckConstraint(
            "(source_run_id IS NULL AND bank IS NOT NULL AND btrim(bank) <> '') OR "
            "(source_run_id IS NOT NULL AND bank IS NULL AND lot IS NULL AND passage IS NULL)",
            name="chk_seed_link_source",
        ),
        sa.CheckConstraint(
            "passage >= 0 AND volume_ml > 0 AND volume_ml < 'Infinity'", name="chk_seed_link_values"
        ),
        sa.UniqueConstraint(
            "run_id",
            "source_run_id",
            "bank",
            "lot",
            "passage",
            "transferred_at",
            name="uq_seed_link",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index("idx_seed_links_source", "seed_links", ["workspace_id", "source_run_id"])
    # A real row version serializes competing paths even under repeatable read, where
    # an advisory lock alone leaves the second writer looking at an old snapshot.
    op.execute("""
        CREATE FUNCTION check_seed_cycle() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          UPDATE workspaces SET name = name WHERE id = NEW.workspace_id;
          IF EXISTS (
            WITH RECURSIVE upstream(id) AS (
              SELECT NEW.source_run_id
              UNION
              SELECT s.source_run_id FROM seed_links s JOIN upstream u ON s.run_id = u.id
              WHERE s.workspace_id = NEW.workspace_id
            )
            SELECT FROM upstream WHERE id = NEW.run_id
          ) THEN
            RAISE EXCEPTION 'Seed link would create a cycle'
              USING ERRCODE = '23514', CONSTRAINT = 'chk_seed_link_cycle';
          END IF;
          RETURN NULL;
        END $$;
        CREATE TRIGGER seed_link_cycle AFTER INSERT OR UPDATE ON seed_links
          FOR EACH ROW WHEN (NEW.source_run_id IS NOT NULL) EXECUTE FUNCTION check_seed_cycle();
    """)


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM seed_links)")):
        raise RuntimeError("Remove seed links before downgrading.")
    op.drop_table("seed_links")
    op.execute("DROP FUNCTION check_seed_cycle()")
