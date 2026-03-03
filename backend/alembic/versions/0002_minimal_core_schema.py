"""Minimal core schema for bioprocess measurements.

Revision ID: 0002
Revises: 0001
Create Date: 2025-09-04 00:00:01
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the initial core schema tables and seed reference data."""
    # Extensions
    op.execute('CREATE EXTENSION IF NOT EXISTS "uuid-ossp";')

    # Units reference table
    op.create_table(
        "units",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("uuid_generate_v4()"),
        ),
        sa.Column("symbol", sa.String(20), nullable=False, unique=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("unit_type", sa.String(50), nullable=False),
        sa.Column("conversion_factor", sa.Numeric(15, 6), nullable=True),
        sa.Column(
            "base_unit_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("units.id"), nullable=True
        ),
        sa.Column(
            "created_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column(
            "updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP")
        ),
    )
    op.create_index("idx_units_type", "units", ["unit_type"])

    # Measurement types reference table
    op.create_table(
        "measurement_types",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("uuid_generate_v4()"),
        ),
        sa.Column("code", sa.String(50), nullable=False, unique=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("description", sa.Text, nullable=True),
        sa.Column("default_unit_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("units.id")),
        sa.Column("data_type", sa.String(20), nullable=False, server_default="numeric"),
        sa.Column("valid_range_min", sa.Numeric(15, 6), nullable=True),
        sa.Column("valid_range_max", sa.Numeric(15, 6), nullable=True),
        sa.Column("metadata_schema", postgresql.JSONB, nullable=True),
        sa.Column(
            "created_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column(
            "updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.CheckConstraint(
            "data_type IN ('numeric','text','binary','json')",
            name="chk_measurement_types_data_type",
        ),
    )
    op.create_index("idx_measurement_types_code", "measurement_types", ["code"])

    # File tracking table for provenance; created before measurements for FK order.
    op.create_table(
        "uploaded_files",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("uuid_generate_v4()"),
        ),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("file_size", sa.Integer, nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="completed"),
        sa.Column("upload_metadata", postgresql.JSONB, nullable=True),
        sa.Column(
            "created_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.CheckConstraint(
            "status IN ('processing','completed','failed')", name="chk_uploaded_files_status"
        ),
    )

    # Core measurements table
    op.create_table(
        "measurements",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("uuid_generate_v4()"),
        ),
        sa.Column(
            "file_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("uploaded_files.id"),
            nullable=True,
        ),
        sa.Column(
            "measurement_type_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("measurement_types.id"),
            nullable=False,
        ),
        sa.Column("time_hours", sa.Float, nullable=False),
        sa.Column(
            "unit_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("units.id"), nullable=True
        ),
        sa.Column("quality", sa.String(20), nullable=False, server_default="good"),
        sa.Column("metadata", postgresql.JSONB, nullable=True),
        sa.Column("value_numeric", sa.Float, nullable=True),
        sa.Column("value_text", sa.Text, nullable=True),
        sa.Column("value_json", postgresql.JSONB, nullable=True),
        sa.Column("binary_data", sa.LargeBinary, nullable=True),
        sa.CheckConstraint("quality IN ('good','suspect','bad')", name="chk_measurements_quality"),
        sa.CheckConstraint(
            "(value_numeric IS NOT NULL)::int + (value_text IS NOT NULL)::int + "
            + "(value_json IS NOT NULL)::int + (binary_data IS NOT NULL)::int = 1",
            name="chk_measurements_one_value",
        ),
    )
    op.create_index(
        "idx_measurements_type_time",
        "measurements",
        ["measurement_type_id", sa.text("time_hours DESC")],
    )
    op.create_index(
        "idx_measurements_metadata_gin", "measurements", ["metadata"], postgresql_using="gin"
    )

    # Seed units
    op.execute("""
        INSERT INTO units (symbol, name, unit_type)
        VALUES
          ('%', 'percent', 'dimensionless'),
          ('kg', 'kilogram', 'mass'),
          ('mmol/L*hr', 'millimoles per liter per hour', 'rate_density'),
          ('C', 'degree Celsius', 'temperature'),
          ('RPM', 'revolutions per minute', 'rotational_speed'),
          ('L', 'liter', 'volume'),
          ('g/L', 'grams per liter', 'concentration'),
          ('g/L/h', 'grams per liter per hour', 'productivity'),
          ('1', 'dimensionless', 'dimensionless')
        ON CONFLICT (symbol) DO NOTHING;
    """)

    # Seed measurement_types (using subqueries to resolve default unit)
    op.execute("""
        INSERT INTO measurement_types (
            code, name, description, default_unit_id, data_type, valid_range_min, valid_range_max
        )
        VALUES
          (
            'od_600', 'Optical density at 600 nm', NULL,
            (SELECT id FROM units WHERE symbol='1'), 'numeric', NULL, NULL
          ),
          (
            'product', 'Cumulative product mass', NULL,
            (SELECT id FROM units WHERE symbol='kg'), 'numeric', NULL, NULL
          ),
          (
            'do', 'Dissolved oxygen', NULL,
            (SELECT id FROM units WHERE symbol='%'), 'numeric', NULL, NULL
          ),
          (
            'glucose_delivered', 'Glucose delivered', NULL,
            (SELECT id FROM units WHERE symbol='kg'), 'numeric', NULL, NULL
          ),
          (
            'feed_delivered', 'Feed delivered', NULL,
            (SELECT id FROM units WHERE symbol='kg'), 'numeric', NULL, NULL
          ),
          (
            'cer', 'CO2 evolution rate', NULL,
            (SELECT id FROM units WHERE symbol='mmol/L*hr'), 'numeric', NULL, NULL
          ),
          (
            'vessel_weight', 'Vessel weight', NULL,
            (SELECT id FROM units WHERE symbol='kg'), 'numeric', NULL, NULL
          ),
          (
            'ph', 'Acidity (pH)', NULL,
            (SELECT id FROM units WHERE symbol='1'), 'numeric', 0, 14
          ),
          (
            'temperature', 'Temperature', NULL,
            (SELECT id FROM units WHERE symbol='C'), 'numeric', NULL, NULL
          ),
          (
            'agitation', 'Agitation rate', NULL,
            (SELECT id FROM units WHERE symbol='RPM'), 'numeric', NULL, NULL
          ),
          (
            'base_weight', 'Base weight', NULL,
            (SELECT id FROM units WHERE symbol='kg'), 'numeric', NULL, NULL
          ),
          (
            'vessel_volume', 'Vessel volume', NULL,
            (SELECT id FROM units WHERE symbol='L'), 'numeric', NULL, NULL
          ),
          (
            'glucose', 'Glucose concentration', NULL,
            (SELECT id FROM units WHERE symbol='g/L'), 'numeric', NULL, NULL
          ),
          (
            'dry_cell_weight', 'Biomass concentration', NULL,
            (SELECT id FROM units WHERE symbol='g/L'), 'numeric', NULL, NULL
          ),
          (
            'product_concentration', 'Product concentration', NULL,
            (SELECT id FROM units WHERE symbol='g/L'), 'numeric', NULL, NULL
          ),
          (
            'productivity', 'Volumetric productivity', NULL,
            (SELECT id FROM units WHERE symbol='g/L/h'), 'numeric', NULL, NULL
          ),
          (
            'yield', 'Yield', NULL,
            (SELECT id FROM units WHERE symbol='%'), 'numeric', NULL, NULL
          )
        ON CONFLICT (code) DO NOTHING;
    """)


def downgrade() -> None:
    """Drop the core schema tables in reverse dependency order."""
    # Drop in reverse dependency order
    op.drop_index("idx_measurements_metadata_gin", table_name="measurements")
    op.drop_index("idx_measurements_type_time", table_name="measurements")
    op.drop_table("measurements")

    op.drop_table("uploaded_files")

    op.drop_index("idx_measurement_types_code", table_name="measurement_types")
    op.drop_table("measurement_types")

    op.drop_index("idx_units_type", table_name="units")
    op.drop_table("units")
