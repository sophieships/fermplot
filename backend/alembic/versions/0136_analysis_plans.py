"""Create immutable experiment analysis plans and pin convention version 1 for existing designs.

Alpha needs no corpus reload. Downgrade removes backfilled pins and refuses to discard
any authored analysis plan history.

Revision ID: analysis_plan_20261205_01
Revises: quality_rules_20261205_01
Create Date: 2026-12-05
"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "analysis_plan_20261205_01"
down_revision = "quality_rules_20261205_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the analysis plan revision table and backfill first-use pins."""
    from app.core.digests import ARTIFACT_V1, canonical_bytes, sha256_hex

    op.create_table(
        "experiment_analysis_plan_revisions",
        sa.Column("id", sa.Uuid(), server_default=sa.text("uuid_generate_v4()"), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("experiment_id", sa.Uuid(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("document", JSONB(), nullable=False),
        sa.Column("document_digest", sa.String(), nullable=False),
        sa.Column(
            "convention_version_id",
            sa.Uuid(),
            sa.ForeignKey("analysis_convention_versions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("cause", sa.Text(), nullable=False),
        sa.Column("first_use_operation", sa.Text()),
        sa.Column("after_results", sa.Boolean(), nullable=False),
        sa.Column("results_evidence", JSONB(), nullable=False),
        sa.Column("correction", sa.Boolean(), nullable=False),
        sa.Column("correction_evidence", sa.Text()),
        sa.Column("reason", sa.Text()),
        sa.Column("change_id", sa.Uuid()),
        sa.Column(
            "created_at", sa.TIMESTAMP(timezone=True), nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.UniqueConstraint("experiment_id", "revision", name="uq_analysis_plan_experiment_revision"),
        sa.ForeignKeyConstraint(
            ["experiment_id", "workspace_id"],
            ["experiments.id", "experiments.workspace_id"],
            ondelete="CASCADE",
            name="fk_analysis_plan_experiment",
        ),
        sa.ForeignKeyConstraint(
            ["change_id", "experiment_id", "workspace_id"],
            ["experiment_changes.id", "experiment_changes.experiment_id", "experiment_changes.workspace_id"],
            deferrable=True,
            initially="DEFERRED",
            name="fk_analysis_plan_change",
        ),
        sa.CheckConstraint(
            "revision >= 1 AND cause IN ('first_use', 'revision') AND "
            "(cause = 'first_use') = (revision = 1) AND "
            "(cause = 'first_use') = (first_use_operation IS NOT NULL)",
            name="chk_analysis_plan_revision",
        ),
        sa.CheckConstraint(
            "(first_use_operation IS NOT DISTINCT FROM 'backfill') = (change_id IS NULL)",
            name="chk_analysis_plan_change",
        ),
        sa.CheckConstraint(
            "NOT correction OR (correction_evidence IS NOT NULL "
            "AND correction_evidence ~ '[^[:space:]]')",
            name="chk_analysis_plan_correction",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(results_evidence) = 'object' AND "
            "after_results = (results_evidence <> '{}'::jsonb)",
            name="chk_analysis_plan_results",
        ),
    )
    document = canonical_bytes({"schema_version": 1}, ARTIFACT_V1)
    op.execute(sa.text("""
        INSERT INTO experiment_analysis_plan_revisions (
            workspace_id, experiment_id, revision, document, document_digest,
            convention_version_id, cause, first_use_operation, after_results,
            results_evidence, correction
        )
        SELECT e.workspace_id, e.id, 1, CAST(:document AS jsonb), :digest,
               v.id, 'first_use', 'backfill', false, '{}'::jsonb, false
        FROM experiments e CROSS JOIN analysis_convention_versions v
        WHERE v.version = 1 AND (
            EXISTS (SELECT 1 FROM factor_definitions WHERE experiment_id = e.id)
            OR EXISTS (SELECT 1 FROM experiment_design_units WHERE experiment_id = e.id)
            OR EXISTS (SELECT 1 FROM condition_assignments WHERE experiment_id = e.id)
            OR EXISTS (SELECT 1 FROM experiment_response_definitions WHERE experiment_id = e.id)
            OR EXISTS (SELECT 1 FROM runs WHERE experiment_id = e.id)
        )
    """).bindparams(document=document.decode(), digest=sha256_hex(document)))
    op.execute("""
        CREATE TRIGGER trg_analysis_plan_immutable
        BEFORE UPDATE ON experiment_analysis_plan_revisions
        FOR EACH ROW EXECUTE FUNCTION public.fermplot_refuse_update();
        CREATE TRIGGER trg_analysis_plan_retained
        BEFORE DELETE ON experiment_analysis_plan_revisions
        FOR EACH ROW EXECUTE FUNCTION public.fermplot_retain_experiment_history();
    """)


def downgrade() -> None:
    """Remove the table only when its rows are all migration backfills."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE experiment_analysis_plan_revisions IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("""
        SELECT 1 FROM experiment_analysis_plan_revisions
        WHERE first_use_operation IS DISTINCT FROM 'backfill' LIMIT 1
    """)):
        raise RuntimeError("Authored analysis plan history requires a backup to downgrade")
    op.drop_table("experiment_analysis_plan_revisions")
