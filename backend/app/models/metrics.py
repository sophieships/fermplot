"""The metric catalogue: a metric definition, its revision history and its sub-metric links."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import text

from app.core.quantity_kinds import PLAIN_KINDS, SPECIES_KINDS
from app.models.base import Base
from app.models.core import vocabulary_check


class MeasurementType(Base):
    """Standardized measurement types: data type, units, validation ranges, and metadata schema.

    Attributes:
        id: Primary key UUID, auto-generated.
        code: Unique internal code (e.g., 'do_percent', 'ph', 'temperature_c').
        name: Human-readable name (e.g., 'Dissolved oxygen', 'pH', 'Temperature').
        description: Detailed description of measurement and methodology.
        default_unit_id: Reference to default unit for this measurement type.
        data_type: Expected data type ('numeric', 'text', 'json', 'binary').
        valid_range_min: Minimum valid value for numeric measurements.
        valid_range_max: Maximum valid value for numeric measurements.
        quality_rules: Per-metric quality-rule configuration.
        metadata_schema: JSON schema for validating measurement metadata.
        created_at: Timestamp of measurement type creation.
        updated_at: Timestamp of last modification.
        alternative_names: List of alternative names for fuzzy matching.
        method: Assay or analytical method qualifier (optional).
        basis: Reporting basis qualifier such as wet_weight or dry_weight (optional).
        wavelength: Wavelength qualifier for optics-based metrics (optional).
        assay_type: Acquisition mode qualifier such as offline or inline (optional).
        is_timeseries: Whether this metric is time-series data (default True).
        measurement_category: Category classification (e.g., 'process_variable').
        is_active: Whether metric is active for resolution (default True).
        is_reviewed: Whether metric has been reviewed/validated (default True).
        analysis_role: Role in analysis calculations ('biomass', 'product', 'substrate', 'peak').
        quantity_kind: Kind of quantity the metric reports; NULL when unclassified.
        species: Code of the species a species kind is a quantity of.
        reported_as: Code of the species the value is stated as, such as ammonia as nitrogen.
        current_version: Mutable definition version counter for revision history.
    """

    __tablename__ = "measurement_types"
    __table_args__ = (
        CheckConstraint(
            "data_type IN ('numeric','text','binary','json')",
            name="chk_measurement_types_data_type",
        ),
        CheckConstraint(
            vocabulary_check("quantity_kind", SPECIES_KINDS + PLAIN_KINDS),
            name="chk_measurement_types_quantity_kind",
        ),
        CheckConstraint(
            "species ~ '^[a-z][a-z0-9_]*$'", name="chk_measurement_types_species_format"
        ),
        CheckConstraint(
            "(species IS NOT NULL) = (quantity_kind IS NOT NULL AND "
            f"{vocabulary_check('quantity_kind', SPECIES_KINDS)})",
            name="chk_measurement_types_species_pairing",
        ),
        CheckConstraint(
            "reported_as IS NULL OR (species IS NOT NULL AND reported_as <> species)",
            name="chk_measurement_types_reported_as",
        ),
        Index("idx_measurement_types_code", "code"),
        Index(
            "idx_measurement_types_alt_names",
            "alternative_names",
            postgresql_using="gin",
        ),
        Index("idx_measurement_types_active_reviewed", "is_active", "is_reviewed"),
        Index("idx_measurement_types_analysis_role", "analysis_role"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    code: Mapped[str] = mapped_column(String(50), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    default_unit_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("units.id"), nullable=True
    )
    data_type: Mapped[str] = mapped_column(String(20), nullable=False, server_default="numeric")
    valid_range_min: Mapped[Decimal | None] = mapped_column(Numeric(15, 6), nullable=True)
    valid_range_max: Mapped[Decimal | None] = mapped_column(Numeric(15, 6), nullable=True)
    quality_rules: Mapped[Any] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    metadata_schema: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    alternative_names: Mapped[Any] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    method: Mapped[str | None] = mapped_column(String(100), nullable=True)
    basis: Mapped[str | None] = mapped_column(String(100), nullable=True)
    wavelength: Mapped[float | None] = mapped_column(Float, nullable=True)
    assay_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    is_timeseries: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    measurement_category: Mapped[str | None] = mapped_column(String(50), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    is_reviewed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    # 'biomass', 'product', 'substrate', 'peak'
    analysis_role: Mapped[str | None] = mapped_column(String(20), nullable=True)
    quantity_kind: Mapped[str | None] = mapped_column(String(40), nullable=True)
    species: Mapped[str | None] = mapped_column(
        String(50), ForeignKey("species.code", ondelete="RESTRICT"), nullable=True
    )
    reported_as: Mapped[str | None] = mapped_column(
        String(50), ForeignKey("species.code", ondelete="RESTRICT"), nullable=True
    )
    current_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    created_at: Mapped[datetime | None] = mapped_column(
        "created_at",
        TIMESTAMP(timezone=True),
        nullable=True,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        "updated_at",
        TIMESTAMP(timezone=True),
        nullable=True,
        server_default=text("CURRENT_TIMESTAMP"),
        onupdate=text("CURRENT_TIMESTAMP"),
    )

    @property
    def display_name(self) -> str:
        """Use the stable code for legacy metrics saved without a name."""
        return self.name if self.name.strip() else self.code


class MetricRevision(Base):
    """Historical snapshot of a metric definition before a mutable edit.

    Attributes:
        id: Primary key UUID, auto-generated.
        measurement_type_id: Reference to the revised metric definition.
        version: Version number captured before the change was applied.
        changed_by: Human or service actor responsible for the edit.
        changed_at: Timestamp when the revision snapshot was recorded.
        snapshot: JSONB copy of the metric fields at that version.
        change_note: Optional note describing why the change occurred.
    """

    __tablename__ = "metric_revisions"
    __table_args__ = (
        UniqueConstraint(
            "measurement_type_id",
            "version",
            name="uq_metric_revisions_measurement_type_version",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    measurement_type_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("measurement_types.id", ondelete="CASCADE"),
        nullable=False,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    changed_by: Mapped[str] = mapped_column(String(255), nullable=False)
    changed_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    snapshot: Mapped[Any] = mapped_column(JSONB, nullable=False)
    change_note: Mapped[str | None] = mapped_column(Text, nullable=True)


class MetricHierarchy(Base):
    """Parent-child relationships between metrics with priority ordering.

    Attributes:
        parent_metric_id: Reference to parent metric (composite primary key).
        child_metric_id: Reference to child metric (composite primary key).
        priority: Display order within parent (lower = higher priority).
    """

    __tablename__ = "metric_hierarchies"
    __table_args__ = (
        CheckConstraint(
            "parent_metric_id <> child_metric_id",
            name="ck_metric_hierarchies_no_self_ref",
        ),
        Index("idx_metric_hierarchies_child", "child_metric_id"),
    )

    parent_metric_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("measurement_types.id", ondelete="CASCADE"),
        primary_key=True,
    )
    child_metric_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("measurement_types.id", ondelete="CASCADE"),
        primary_key=True,
    )
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
