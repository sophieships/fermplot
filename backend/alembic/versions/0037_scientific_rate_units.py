"""Add empty explicit native-hour result relationships without changing unit facts.

Revision ID: scientific_rates_20260919_01
Revises: response_refresh_20260912_01
Create Date: 2026-09-19
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "scientific_rates_20260919_01"
down_revision = "response_refresh_20260912_01"
branch_labels = None
depends_on = None


PREVIOUS_TARGET_TYPES = (
    "access_request", "artifact", "artifact_request", "assay_result", "board",
    "curation_action", "data_source", "delegated_credential", "derived_metric", "experiment",
    "ingestion_job", "measurement", "metric", "metric_quality_rules", "metric_mapping",
    "pilot_catalogue_plan", "process_phase", "report_export", "report_publication",
    "response_job", "retained_storage", "run", "run_event", "sample", "screening_import",
    "upload", "user",
)


def _audit_targets(values: tuple[str, ...]) -> None:
    members = ", ".join(f"'{value}'" for value in values)
    op.execute("ALTER TABLE audit_logs DROP CONSTRAINT audit_logs_target_type_check")
    op.execute("ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_target_type_check "
               f"CHECK (target_type IN ({members}))")


def upgrade() -> None:
    """Create the empty relation and attach the existing global catalogue fence."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    _audit_targets((*PREVIOUS_TARGET_TYPES, "scientific_rate_unit"))
    op.create_table(
        "scientific_rate_units",
        sa.Column("output_unit_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("units.id", ondelete="RESTRICT"), primary_key=True),
        sa.Column("numerator_unit_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("units.id", ondelete="RESTRICT"), nullable=True),
        sa.CheckConstraint("numerator_unit_id IS NULL OR numerator_unit_id <> output_unit_id",
                           name="chk_scientific_rate_units_numerator"),
    )
    op.execute("""
        CREATE TRIGGER trg_scientific_rate_units_catalog_epoch
        AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON public.scientific_rate_units
        FOR EACH STATEMENT EXECUTE FUNCTION public.fermplot_advance_scientific_catalog_epoch();
    """)


def downgrade() -> None:
    """Remove rate relationship metadata without modifying any existing unit."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_table("scientific_rate_units")
    _audit_targets(PREVIOUS_TARGET_TYPES)
