"""Catalogue, identity, observation and ingestion models sharing the FermPlot metadata registry."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from collections.abc import Iterable
from enum import StrEnum
from fractions import Fraction

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP, UUID
from sqlalchemy.ext.hybrid import hybrid_method
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates
from sqlalchemy.sql import text

from app.models.base import Base
from app.core.exact_ratio import ratio_from_columns, ratio_to_columns
from app.core.attempt_policies import ingestion_attempt_ceiling
from app.core.ingestion_status import INGESTION_JOB, UPLOADED_FILE
from app.core.state_machine import guard_state_column
from app.core.quality import validate_quality_value, validate_validation_flags


def no_infinity_check(column: str, *, nullable: bool) -> str:
    """Build the CHECK expression that keeps an infinity out of a float8 measurement column (#649).

    NaN must stay admissible: ``docs/contracts/fixtures/run-data-bounded-selection.json``
    locks it as a stored "no reading" marker, and ``NaN <> 'Infinity'`` is true in PostgreSQL.
    """
    bounded = f"{column} <> 'Infinity'::float8 AND {column} <> '-Infinity'::float8"
    return f"{column} IS NULL OR ({bounded})" if nullable else bounded


def vocabulary_check(column: str, values: Iterable[str]) -> str:
    """Build the CHECK expression restricting ``column`` to a closed set of strings."""
    return "%s IN (%s)" % (column, ", ".join(f"'{value}'" for value in values))


class AuditAction(StrEnum):
    """Allowed audit action identifiers used by log_event and validated by API schemas."""

    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"
    REVIEW = "review"
    UPLOAD = "upload"
    INGEST = "ingest"
    VERIFY = "verify"


class TargetType(StrEnum):
    """Allowed audit target identifiers used by log_event and API schemas.

    The identity targets (``access_request``, ``user``) are global events:
    their rows carry no ``workspace_id`` even when the event created one.
    """

    ACCESS_REQUEST = "access_request"
    ARTIFACT = "artifact"
    ARTIFACT_REQUEST = "artifact_request"
    ASSAY_RESULT = "assay_result"
    BOARD = "board"
    CURATION_ACTION = "curation_action"
    DATA_SOURCE = "data_source"
    DELEGATED_CREDENTIAL = "delegated_credential"
    DERIVED_METRIC = "derived_metric"
    EXPERIMENT = "experiment"
    INGESTION_JOB = "ingestion_job"
    MEASUREMENT = "measurement"
    METRIC = "metric"
    METRIC_QUALITY_RULES = "metric_quality_rules"
    METRIC_MAPPING = "metric_mapping"
    PILOT_CATALOGUE_PLAN = "pilot_catalogue_plan"
    PROCESS_PHASE = "process_phase"
    REPORT_PUBLICATION = "report_publication"
    RESPONSE_JOB = "response_job"
    RETAINED_STORAGE = "retained_storage"
    RUN = "run"
    RUN_EVENT = "run_event"
    SAMPLE = "sample"
    SCIENTIFIC_RATE_UNIT = "scientific_rate_unit"
    SYSTEM_SETTING = "system_setting"
    UNIT = "unit"
    UPLOAD = "upload"
    USER = "user"


class UnitResolutionState(StrEnum):
    """Persisted outcome of resolving one supplied unit symbol.

    ``ABSENT``, ``RESOLVED`` and ``EXPLICIT_UNRESOLVED`` are the three outcomes the
    resolution service returns. ``ABSENT_DEFAULT`` and ``INCOMPATIBLE`` are the
    ingestion policy's records of what was done with a resolution: a metric default was
    adopted because the source supplied no unit, and a resolved unit shares no base-unit
    root with the metric's canonical unit (``docs/contracts/metric-identity.md``, "Unit
    resolution amendment (2026-08-30)" and its 2026-09-04 delivery amendment).
    """

    ABSENT = "absent"
    ABSENT_DEFAULT = "absent_default"
    RESOLVED = "resolved"
    EXPLICIT_UNRESOLVED = "explicit_unresolved"
    INCOMPATIBLE = "incompatible"


UNIT_RESOLUTION_STATES = tuple(state.value for state in UnitResolutionState)


class ValueCondition(StrEnum):
    """What the source reported for one observation's value, kept apart from its quality.

    Only ``FINITE`` carries a numeric value; every other condition is an unavailable
    observation that breaks plot continuity (``docs/contracts/run-data.md``, "Unavailable
    observation amendment (2026-10-15)").
    """

    FINITE = "finite"
    NAN = "nan"
    POS_INF = "pos_inf"
    NEG_INF = "neg_inf"
    BLANK = "blank"
    INVALID_LEXICAL = "invalid_lexical"


def value_condition_checks(table: str) -> tuple[CheckConstraint, CheckConstraint]:
    """Restrict ``value_condition`` and pair ``finite`` with a stored numeric value."""
    return (
        CheckConstraint(
            vocabulary_check("value_condition", ValueCondition),
            name=f"chk_{table}_value_condition",
        ),
        CheckConstraint(
            "(value_condition = 'finite') = (value_numeric IS NOT NULL)",
            name=f"chk_{table}_value_condition_numeric",
        ),
    )


CURATED_FINITE_VALUE_SQL = (
    "(value_numeric IS NOT NULL AND value_numeric <> 'NaN'::double precision)"
)


def curated_value_condition_checks() -> tuple[CheckConstraint, CheckConstraint]:
    """Pair ``finite`` with a finite curated value; NaN is the curated no-reading marker."""
    return (
        CheckConstraint(
            vocabulary_check("value_condition", ValueCondition),
            name="chk_measurements_value_condition",
        ),
        CheckConstraint(
            f"(value_condition = 'finite') = {CURATED_FINITE_VALUE_SQL}",
            name="chk_measurements_value_condition_numeric",
        ),
    )


# `incompatible` is a normalized row's record of a conversion that was refused; a mapping
# never holds it (docs/contracts/metric-identity.md, "Where the state is persisted").
MAPPING_UNIT_RESOLUTION_STATES = tuple(
    state for state in UNIT_RESOLUTION_STATES if state != UnitResolutionState.INCOMPATIBLE
)


MAPPING_UNIT_BEARING_STATES = (
    UnitResolutionState.RESOLVED.value,
    UnitResolutionState.ABSENT_DEFAULT.value,
)


def mapping_unit_state_fits(unit_resolution: str, unit_id: object | None) -> bool:
    """Say whether a mapping's unit state agrees with whether it carries a unit."""
    return (unit_resolution in MAPPING_UNIT_BEARING_STATES) == (unit_id is not None)


def unit_resolution_check(column: str, states: tuple[str, ...] = UNIT_RESOLUTION_STATES) -> str:
    """Build the CHECK expression restricting a column to the given resolution states."""
    allowed = ",".join(f"'{state}'" for state in states)
    return f"{column} IN ({allowed})"


class ScientificCatalogEpoch(Base):
    """Transactional publication identity shared by metrics, units and unit aliases.

    Attributes:
        id: Retained singleton identity, always one.
        revision: Monotonic revision advanced in the catalogue writer's transaction.
    """

    __tablename__ = "scientific_catalog_epoch"
    __table_args__ = (
        CheckConstraint("id = 1", name="chk_scientific_catalog_epoch_singleton"),
        CheckConstraint("revision >= 0", name="chk_scientific_catalog_epoch_revision"),
    )

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=False)
    revision: Mapped[int] = mapped_column(BigInteger, nullable=False)


class ScientificRateUnit(Base):
    """An explicitly reviewed catalogue result unit per one native hour.

    Attributes:
        output_unit_id: Existing root unit identifying the result.
        numerator_unit_id: Exact difference numerator, or null for inverse hours.
    """

    __tablename__ = "scientific_rate_units"
    __table_args__ = (
        CheckConstraint(
            "numerator_unit_id IS NULL OR numerator_unit_id <> output_unit_id",
            name="chk_scientific_rate_units_numerator",
        ),
    )
    output_unit_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("units.id", ondelete="RESTRICT"), primary_key=True
    )
    numerator_unit_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("units.id", ondelete="RESTRICT")
    )


class Unit(Base):
    """Measurement units with conversion factors and base-unit relationships.

    Attributes:
        id: Primary key UUID, auto-generated.
        symbol: Short unit symbol (e.g., '°C', '%', 'g/L'). Must be unique.
        name: Full unit name (e.g., 'degrees Celsius', 'percent', 'grams per liter').
        unit_type: Category of unit (e.g., 'temperature', 'concentration', 'time').
        conversion_factor_numerator: Numerator of the exact multiplier applied before
            converting to the base unit; set together with its denominator.
        conversion_factor_denominator: Positive denominator of the multiplier; the pair
            is stored in lowest terms.
        conversion_offset_numerator: Numerator of the exact additive offset applied after
            the multiplier; no offset pair means an offset of zero.
        conversion_offset_denominator: Positive denominator of the offset, in lowest terms.
        base_unit_id: Reference to base unit for conversion (optional, self-referential).
        base_unit: Parent unit used as the canonical conversion target.
        derived_units: Child units that normalize through this unit.
        created_at: Timestamp of unit creation.
        updated_at: Timestamp of last unit modification.
    """

    __tablename__ = "units"
    __table_args__ = (
        Index("idx_units_type", "unit_type"),
        CheckConstraint(
            "(conversion_factor_numerator IS NULL) = (conversion_factor_denominator IS NULL) "
            "AND (conversion_factor_numerator IS NULL OR (conversion_factor_denominator > 0 "
            "AND gcd(conversion_factor_numerator, conversion_factor_denominator) = 1))",
            name="chk_units_factor_ratio",
        ),
        CheckConstraint(
            "(conversion_offset_numerator IS NULL) = (conversion_offset_denominator IS NULL) "
            "AND (conversion_offset_numerator IS NULL OR (conversion_offset_denominator > 0 "
            "AND gcd(conversion_offset_numerator, conversion_offset_denominator) = 1))",
            name="chk_units_offset_ratio",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    symbol: Mapped[str] = mapped_column(String(20), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    unit_type: Mapped[str] = mapped_column(String(50), nullable=False)
    conversion_factor_numerator: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    conversion_factor_denominator: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    conversion_offset_numerator: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    conversion_offset_denominator: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    base_unit_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("units.id"), nullable=True
    )
    base_unit = relationship("Unit", remote_side=[id], back_populates="derived_units")
    derived_units = relationship("Unit", back_populates="base_unit")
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
    def conversion_factor_ratio(self) -> Fraction | None:
        """Exact multiplier toward the base unit, or None when not configured."""
        return ratio_from_columns(
            self.conversion_factor_numerator, self.conversion_factor_denominator
        )

    @property
    def conversion_offset_ratio(self) -> Fraction | None:
        """Exact additive offset toward the base unit, or None when not configured."""
        return ratio_from_columns(
            self.conversion_offset_numerator, self.conversion_offset_denominator
        )

    @property
    def conversion_factor(self) -> float | None:
        """Binary64 approximation of the factor for display and API responses."""
        ratio = self.conversion_factor_ratio
        return None if ratio is None else float(ratio)

    @property
    def conversion_offset(self) -> float | None:
        """Binary64 approximation of the offset for display and API responses."""
        ratio = self.conversion_offset_ratio
        return None if ratio is None else float(ratio)

    @property
    def conversion_factor_exact(self) -> str | None:
        """The factor as ratio text, e.g. ``5/9``."""
        ratio = self.conversion_factor_ratio
        return None if ratio is None else str(ratio)

    @property
    def conversion_offset_exact(self) -> str | None:
        """The offset as ratio text, e.g. ``-160/9``."""
        ratio = self.conversion_offset_ratio
        return None if ratio is None else str(ratio)

    def set_conversion_factor(self, ratio: Fraction | None) -> None:
        """Store an exact factor in its two columns; None clears it."""
        self.conversion_factor_numerator, self.conversion_factor_denominator = ratio_to_columns(
            ratio
        )

    def set_conversion_offset(self, ratio: Fraction | None) -> None:
        """Store an exact offset in its two columns; None clears it."""
        self.conversion_offset_numerator, self.conversion_offset_denominator = ratio_to_columns(
            ratio
        )


class UnitAlias(Base):
    """Controlled spelling that resolves to one catalog unit.

    The resolution service matches a supplied symbol against ``Unit.symbol`` and these
    aliases case-sensitively, so an alias is how a second spelling of a unit is admitted
    (``docs/contracts/metric-identity.md``, "Unit resolution amendment (2026-08-30)").

    Attributes:
        id: Primary key UUID, auto-generated.
        unit_id: The unit this spelling resolves to.
        alias: The alternative symbol text; unique across the catalog.
        unit: The resolved unit.
        created_at: Timestamp of alias creation.
    """

    __tablename__ = "unit_aliases"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    unit_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("units.id", ondelete="CASCADE"),
        nullable=False,
    )
    alias: Mapped[str] = mapped_column(String(50), nullable=False, unique=True)
    unit = relationship("Unit")
    created_at: Mapped[datetime] = mapped_column(
        "created_at",
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )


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
        alternative_names: List of alternative names for fuzzy matching (optional).
        molar_mass: Molar mass for concentration conversions (optional).
        method: Assay or analytical method qualifier (optional).
        basis: Reporting basis qualifier such as wet_weight or dry_weight (optional).
        wavelength: Wavelength qualifier for optics-based metrics (optional).
        assay_type: Acquisition mode qualifier such as offline or inline (optional).
        is_timeseries: Whether this metric is time-series data (default True).
        measurement_category: Category classification (e.g., 'process_variable').
        is_active: Whether metric is active for resolution (default True).
        is_reviewed: Whether metric has been reviewed/validated (default True).
        analysis_role: Role in analysis calculations ('biomass', 'product', 'substrate', 'peak').
        current_version: Mutable definition version counter for revision history.
    """

    __tablename__ = "measurement_types"
    __table_args__ = (
        CheckConstraint(
            "data_type IN ('numeric','text','binary','json')",
            name="chk_measurement_types_data_type",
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
    alternative_names: Mapped[Any | None] = mapped_column(JSONB, nullable=True, default=list)
    molar_mass: Mapped[float | None] = mapped_column(Float, nullable=True)
    method: Mapped[str | None] = mapped_column(String(100), nullable=True)
    basis: Mapped[str | None] = mapped_column(String(100), nullable=True)
    wavelength: Mapped[float | None] = mapped_column(Float, nullable=True)
    assay_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    is_timeseries: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    measurement_category: Mapped[str | None] = mapped_column(String(50), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    is_reviewed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    # 'biomass', 'product', 'substrate', 'peak'
    analysis_role: Mapped[str | None] = mapped_column(
        String(20), nullable=True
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


class Workspace(Base):
    """Authorization and data-ownership boundary for private product records.

    Attributes:
        id: Stable UUID used by ownership and membership references.
        slug: Stable URL-safe workspace identifier.
        name: Human-readable workspace name.
        status: Lifecycle state (active, archived, or quarantined).
        created_at: Timestamp of record creation.
        updated_at: Timestamp of last modification.
    """

    __tablename__ = "workspaces"
    __table_args__ = (
        CheckConstraint(
            "status IN ('active','archived','quarantined')",
            name="chk_workspaces_status",
        ),
        Index("idx_workspaces_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    slug: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="active")
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
        onupdate=text("CURRENT_TIMESTAMP"),
    )


class User(Base):
    """Human user account for interactive access and audit attribution.

    Attributes:
        id: Primary key UUID, auto-generated.
        email: Unique email address used for identity lookup.
        display_name: Human-readable name shown in UI and audit views.
        password_hash: Argon2 hash of the sign-in password; NULL for accounts
            that have never been given one.
        is_active: Whether the user can authenticate and act in the system.
        link_generation: The generation every live invite link carries; raising it
            retires every earlier invite.
        reset_generation: The generation every live reset link carries; raising it
            retires every earlier reset link.
        created_at: Timestamp of record creation.
        updated_at: Timestamp of last modification.
    """

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    link_generation: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    reset_generation: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
        onupdate=text("CURRENT_TIMESTAMP"),
    )


class Role(Base):
    """Named RBAC role assigned to users.

    Attributes:
        id: Primary key UUID, auto-generated.
        name: Unique role name (admin, scientist, technician, viewer).
        description: Human-readable description of the role's purpose.
    """

    __tablename__ = "roles"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    name: Mapped[str] = mapped_column(String(50), nullable=False, unique=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)


ROLE_NAMES: frozenset[str] = frozenset({"admin", "scientist", "technician", "viewer"})


class UserRole(Base):
    """Join table mapping users to roles with assignment metadata.

    Attributes:
        user_id: Reference to the assigned user.
        role_id: Reference to the assigned role.
        assigned_at: Timestamp when the role was granted.
        assigned_by: Nullable UUID of the assigning actor for audit provenance.
    """

    __tablename__ = "user_roles"
    __table_args__ = (Index("idx_user_roles_role_id", "role_id"),)

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    role_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("roles.id", ondelete="CASCADE"),
        primary_key=True,
    )
    assigned_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    assigned_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)


class ServicePrincipal(Base):
    """Non-human actor used for API-key authentication and automation.

    Attributes:
        id: Primary key UUID, auto-generated.
        name: Human-readable identifier for the service or integration.
        api_key_hash: Stored SHA256 hash for API key authentication lookup.
        is_active: Whether the principal can still authenticate.
        created_at: Timestamp of record creation.
    """

    __tablename__ = "service_principals"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    api_key_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
        onupdate=text("CURRENT_TIMESTAMP"),
    )


class ServicePrincipalRole(Base):
    """Join table mapping service principals to roles with assignment metadata.

    Attributes:
        service_principal_id: Reference to the assigned service principal.
        role_id: Reference to the assigned role.
        assigned_at: Timestamp when the role was granted.
        assigned_by: Nullable UUID of the assigning actor for audit provenance.
    """

    __tablename__ = "service_principal_roles"
    __table_args__ = (Index("idx_service_principal_roles_role_id", "role_id"),)

    service_principal_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("service_principals.id", ondelete="CASCADE"),
        primary_key=True,
    )
    role_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("roles.id", ondelete="CASCADE"),
        primary_key=True,
    )
    assigned_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    assigned_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)


class WorkspaceMembership(Base):
    """Workspace role assigned to exactly one human or service principal.

    Attributes:
        id: Primary key UUID.
        workspace_id: Workspace receiving the membership.
        role_id: Workspace role vocabulary entry.
        user_id: Human principal when this is a user membership.
        service_principal_id: Service principal for automation membership.
        is_active: Whether this membership currently grants access.
        created_at: Timestamp of membership creation.
        updated_at: Timestamp of last modification.
    """

    __tablename__ = "workspace_memberships"
    __table_args__ = (
        CheckConstraint(
            "(user_id IS NOT NULL AND service_principal_id IS NULL) OR "
            "(user_id IS NULL AND service_principal_id IS NOT NULL)",
            name="chk_workspace_memberships_one_principal",
        ),
        UniqueConstraint(
            "workspace_id",
            "user_id",
            name="uq_workspace_memberships_user",
        ),
        UniqueConstraint(
            "workspace_id",
            "service_principal_id",
            name="uq_workspace_memberships_service",
        ),
        UniqueConstraint("id", "workspace_id", name="uq_workspace_memberships_id_workspace"),
        Index("idx_workspace_memberships_workspace_active", "workspace_id", "is_active"),
        Index("idx_workspace_memberships_user_active", "user_id", "is_active"),
        Index(
            "idx_workspace_memberships_service_active",
            "service_principal_id",
            "is_active",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    role_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("roles.id", ondelete="RESTRICT"),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
    )
    service_principal_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("service_principals.id", ondelete="CASCADE"),
        nullable=True,
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
        onupdate=text("CURRENT_TIMESTAMP"),
    )


class AccessRequest(Base):
    """A sign-up request and its decision; decided rows are kept so a person may apply again.

    Attributes:
        id: Primary key UUID, auto-generated.
        email: Normalized address the requester signed up with.
        display_name: Name the requester gave.
        organization: Optional lab or company name.
        reason: Optional free-text note from the requester.
        status: ``pending``, ``approved``, or ``declined``.
        created_at: When the request was submitted.
        decided_at: When it was approved or declined; NULL while pending.
        decided_by_user_id: The administrator who decided; NULL while pending.
        user_id: The account approval created; NULL unless approved.
        approval_idempotency_key: Client key the approval was sent with, if any.
        approval_request_hash: Canonical hash of the keyed approval request.
        invite_expires_at: When the approval's invite stops being accepted.
    """

    __tablename__ = "access_requests"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'approved', 'declined')",
            name="chk_access_requests_status",
        ),
        CheckConstraint(
            "(approval_idempotency_key IS NULL) = (approval_request_hash IS NULL) "
            "AND (approval_idempotency_key IS NULL OR status = 'approved')",
            name="chk_access_requests_approval_key",
        ),
        Index("idx_access_requests_status_created", "status", "created_at"),
        Index(
            "uq_access_requests_pending_email",
            text("lower(btrim(email))"),
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    organization: Mapped[str | None] = mapped_column(String(255), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="pending")
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    decided_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    decided_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    approval_idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    approval_request_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    invite_expires_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )


class SessionRevocationReason(StrEnum):
    """Why a session family was revoked; ``unrecorded`` was written only by a migration."""

    LOGOUT = "logout"
    REUSE_DETECTED = "reuse_detected"
    PASSWORD_CHANGED = "password_changed"
    DEACTIVATED = "deactivated"
    LIFETIME_EXCEEDED = "lifetime_exceeded"
    DEMO_UNSAFE = "demo_unsafe"
    UNRECORDED = "unrecorded"


class UserSession(Base):
    """One browser session's refresh-token family; a retired ``jti`` presented again revokes it.

    Attributes:
        id: Primary key UUID, generated by the application so it can be signed
            into the first refresh token before the row is flushed.
        user_id: The account the session belongs to; cascades on delete.
        current_token_id: ``jti`` of the refresh token most recently issued.
        previous_token_id: ``jti`` most recently rotated away from; honoured
            for a short grace after ``last_rotated_at``. NULL before the first rotation.
        created_at: When the session started.
        last_rotated_at: When the refresh token was last rotated.
        revoked_at: When the family was revoked; NULL while live.
        revoked_reason: One of ``SessionRevocationReason``; NULL exactly while
            ``revoked_at`` is.
        user_agent: The browser that started the session.
        ip_address: The address that started the session, as the proxy reported it.
    """

    __tablename__ = "user_sessions"
    __table_args__ = (
        CheckConstraint(
            "(revoked_at IS NULL) = (revoked_reason IS NULL)",
            name="chk_user_sessions_revocation_coherent",
        ),
        CheckConstraint(
            vocabulary_check("revoked_reason", SessionRevocationReason),
            name="chk_user_sessions_revoked_reason",
        ),
        Index("idx_user_sessions_user_live", "user_id", "revoked_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    current_token_id: Mapped[str] = mapped_column(String(32), nullable=False)
    previous_token_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    last_rotated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    revoked_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    revoked_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(255), nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(45), nullable=True)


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


class UploadedFile(Base):
    """Uploaded CSV file record: on-disk path, processing status, and processing metadata.

    Attributes:
        id: Primary key UUID, auto-generated.
        workspace_id: Required direct workspace owner.
        filename: Original filename of uploaded CSV.
        file_path: Durable on-disk path for the stored source file.
        file_size: Size of uploaded file in bytes.
        status: Processing status ('processing', 'completed', 'failed').
        upload_metadata: JSONB containing processing and context metadata.
        created_at: Timestamp of initial file upload.
    """

    __tablename__ = "uploaded_files"
    __table_args__ = (
        CheckConstraint(
            "status IN ('processing','completed','failed')",
            name="chk_uploaded_files_status",
        ),
        UniqueConstraint("id", "workspace_id", name="uq_uploaded_files_id_workspace"),
        Index("idx_uploaded_files_workspace_created", "workspace_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    file_size: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="completed")
    upload_metadata: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(
        "created_at",
        TIMESTAMP(timezone=True),
        nullable=True,
        server_default=text("CURRENT_TIMESTAMP"),
    )


class Measurement(Base):
    """Curated time-series measurement rows: the public read surface for run data.

    The quality vocabulary is locked by ``docs/contracts/measurement-rw.md``.

    Attributes:
        id: Primary key UUID, auto-generated.
        workspace_id: Required direct workspace owner.
        file_id: Reference to source uploaded file (optional for manual entries).
        run_id: Reference to parent run (nullable for legacy data).
        measurement_type_id: Reference to measurement type definition.
        measurement_type_version: Metric definition version used to create the row.
        acquisition_id: Recorded observation stream, or NULL for unresolved legacy lineage.
        acquisition_source_segment_id: Source channel that supplied the observation.
        observation_origin: Stable source coordinates or manual-entry identity.
        time_hours: Time point in hours since experiment start.
        ts_utc: Absolute timestamp in UTC (nullable for hours-only data).
        ts_raw: Original timestamp string from source.
        time_source: Source of time data (controller, historian, export, manual,
            projected from the run origin, unknown).
        timezone: IANA timezone for this measurement.
        unit_id: Reference to measurement unit (optional if specified in metadata).
        quality: Locked quality indicator (`good`, `suspect`, `bad`) per
            ``docs/contracts/measurement-rw.md``.
        measurement_metadata: JSONB containing variable names, units, processing info.
        value_numeric: Numeric measurement value (most common).
        value_text: Text-based measurement value.
        value_json: JSON/structured measurement value.
        binary_data: Binary measurement data.
    """

    __tablename__ = "measurements"
    __table_args__ = (
        CheckConstraint(
            "((value_numeric IS NOT NULL)::integer + "
            "(value_text IS NOT NULL)::integer + "
            "(value_json IS NOT NULL)::integer + "
            "(binary_data IS NOT NULL)::integer) = 1",
            name="chk_measurements_one_value",
        ),
        CheckConstraint(
            "quality IN ('good','suspect','bad')",
            name="chk_measurements_quality",
        ),
        CheckConstraint(
            no_infinity_check("time_hours", nullable=False),
            name="chk_measurements_time_hours_not_infinite",
        ),
        CheckConstraint(
            no_infinity_check("value_numeric", nullable=True),
            name="chk_measurements_value_numeric_not_infinite",
        ),
        *curated_value_condition_checks(),
        Index(
            "idx_measurements_run_type_time",
            "run_id",
            "measurement_type_id",
            text("time_hours DESC"),
        ),
        Index(
            "idx_measurements_file_type_time",
            "file_id",
            "measurement_type_id",
            text("time_hours DESC"),
        ),
        Index(
            "idx_measurements_run_quality",
            "run_id",
            "quality",
            postgresql_include=["workspace_id"],
        ),
        Index("idx_measurements_normalized_measurement_id", "normalized_measurement_id"),
        Index("idx_measurements_ingestion_job_id", "ingestion_job_id"),
        Index(
            "uq_measurements_generation_normalized",
            "ingestion_job_id",
            "normalized_measurement_id",
            unique=True,
            postgresql_where=text(
                "ingestion_job_id IS NOT NULL AND normalized_measurement_id IS NOT NULL"
            ),
        ),
        Index(
            "uq_measurements_generation_acquisition_metric_instant",
            "ingestion_job_id",
            "acquisition_id",
            "measurement_type_id",
            "ts_utc",
            unique=True,
            postgresql_where=text(
                "ts_utc IS NOT NULL AND time_source IS DISTINCT FROM 'projected'"
            ),
        ),
        Index("idx_measurements_metadata_gin", "metadata", postgresql_using="gin"),
        Index("idx_measurements_run_time", "run_id", text("time_hours DESC")),
        Index("idx_measurements_ts_utc", "ts_utc"),
        Index("idx_measurements_run_id_ts_utc", "run_id", "ts_utc"),
        Index(
            "idx_measurements_type_time",
            "measurement_type_id",
            text("time_hours DESC"),
        ),
        UniqueConstraint("id", "workspace_id", name="uq_measurements_id_workspace"),
        Index("idx_measurements_workspace_time", "workspace_id", text("time_hours DESC")),
        ForeignKeyConstraint(
            ["file_id", "workspace_id"],
            ["uploaded_files.id", "uploaded_files.workspace_id"],
            name="measurements_file_id_fkey",
        ),
        ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="measurements_run_id_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["acquisition_id", "workspace_id", "run_id"],
            ["acquisitions.id", "acquisitions.workspace_id", "acquisitions.run_id"],
            name="measurements_acquisition_id_fkey",
            deferrable=True,
            initially="IMMEDIATE",
        ),
        ForeignKeyConstraint(
            ["acquisition_source_segment_id", "acquisition_id"],
            ["acquisition_source_segments.id", "acquisition_source_segments.acquisition_id"],
            name="measurements_acquisition_source_segment_id_fkey",
            deferrable=True,
            initially="IMMEDIATE",
        ),
        CheckConstraint(
            "acquisition_id IS NULL OR (run_id IS NOT NULL AND observation_origin IS NOT NULL)",
            name="chk_measurements_acquisition_origin",
        ),
        Index("idx_measurements_acquisition_id", "acquisition_id"),
        Index("idx_measurements_acquisition_source_segment_id", "acquisition_source_segment_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    file_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    acquisition_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    acquisition_source_segment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    observation_origin: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    measurement_type_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("measurement_types.id"), nullable=False
    )
    measurement_type_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    time_hours: Mapped[float] = mapped_column(Float, nullable=False)
    ts_utc: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    ts_raw: Mapped[str | None] = mapped_column(String(100), nullable=True)
    time_source: Mapped[str | None] = mapped_column(
        String(20), nullable=True, server_default="export"
    )
    timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    unit_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("units.id"), nullable=True
    )
    quality: Mapped[str] = mapped_column(String(20), nullable=False, server_default="good")
    measurement_metadata: Mapped[Any | None] = mapped_column("metadata", JSONB, nullable=True)
    value_numeric: Mapped[float | None] = mapped_column(Float, nullable=True)
    value_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    value_json: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    binary_data: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    normalized_measurement_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("measurements_normalized.id", ondelete="SET NULL"),
        nullable=True,
    )
    value_condition: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=ValueCondition.FINITE.value
    )
    ingestion_job_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ingestion_jobs.id", ondelete="SET NULL"),
        nullable=True,
    )

    @validates("quality")
    def _validate_quality(self, key, value):
        return validate_quality_value(value)


class CurationAction(Base):
    """Ledger entry for one curated measurement correction made through ``CorrectionService``.

    Attributes:
        id: Primary key UUID.
        workspace_id: Required direct workspace owner.
        action_type: Correction action such as ``mark_invalid`` or ``edit_value``.
        status: Action lifecycle status (applied or reversed).
        actor: Human or service actor responsible for the action.
        reason: Required correction reason for executable actions.
        note: Optional deviation note or supporting context.
        affected_measurement_ids: JSON list of curated measurement IDs.
        target_identity: Stable JSON identities for replaying affected rows.
        selection_query: Optional structured selector used to choose rows.
        before_state: JSON snapshot before the correction.
        after_state: JSON snapshot after the correction.
        audit_target_metadata: Structured metadata copied into audit context.
        reversed_action_id: Original action reversed by this action.
        reversed_by_action_id: Reversal action that superseded this action.
        created_at: Timestamp of record creation.
        updated_at: Timestamp of last modification.
    """

    __tablename__ = "curation_actions"
    __table_args__ = (
        CheckConstraint(
            "action_type IN ("
            "'mark_invalid',"
            "'mark_suspect',"
            "'restore_quality',"
            "'add_deviation_note',"
            "'edit_value',"
            "'remap_metric',"
            "'reverse_action'"
            ")",
            name="chk_curation_actions_action_type",
        ),
        CheckConstraint(
            "status IN ('applied','reversed','failed')",
            name="chk_curation_actions_status",
        ),
        CheckConstraint(
            "reversed_by_action_id IS NULL OR status = 'reversed'",
            name="chk_curation_actions_reversed_by_status",
        ),
        Index(
            "uq_curation_actions_one_applied_reversal",
            "reversed_action_id",
            unique=True,
            postgresql_where=text("action_type = 'reverse_action' AND status = 'applied'"),
        ),
        Index("idx_curation_actions_created_at", "created_at"),
        Index("idx_curation_actions_action_type", "action_type"),
        Index("idx_curation_actions_status", "status"),
        UniqueConstraint("id", "workspace_id", name="uq_curation_actions_id_workspace"),
        Index("idx_curation_actions_workspace_created", "workspace_id", "created_at"),
        ForeignKeyConstraint(
            ["reversed_action_id", "workspace_id"],
            ["curation_actions.id", "curation_actions.workspace_id"],
            name="curation_actions_reversed_action_id_fkey",
            ondelete="SET NULL",
            info={"postgresql_set_null_columns": ("reversed_action_id",)},
        ),
        ForeignKeyConstraint(
            ["reversed_by_action_id", "workspace_id"],
            ["curation_actions.id", "curation_actions.workspace_id"],
            name="curation_actions_reversed_by_action_id_fkey",
            ondelete="SET NULL",
            info={"postgresql_set_null_columns": ("reversed_by_action_id",)},
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    action_type: Mapped[str] = mapped_column(String(50), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="applied")
    actor: Mapped[str] = mapped_column(String(255), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    affected_measurement_ids: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    target_identity: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    selection_query: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    before_state: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    after_state: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    audit_target_metadata: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    reversed_action_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
    )
    reversed_by_action_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        "created_at",
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        "updated_at",
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
        onupdate=text("CURRENT_TIMESTAMP"),
    )


class RunMetric(Base):
    """Scalar run-level metrics with no time point, such as final titer or peak OD.

    Attributes:
        id: Primary key UUID, auto-generated.
        run_id: Reference to the parent run this metric belongs to.
        measurement_type_id: Reference to the metric type definition.
        value_numeric: Numeric value (most common for scalar metrics).
        value_text: Text value for non-numeric scalars.
        value_json: Structured data for complex scalar results.
        run_metadata: JSONB for additional context about this metric value.
        created_at: Timestamp of metric creation.
    """

    __tablename__ = "run_metrics"
    __table_args__ = (
        Index("idx_run_metrics_run", "run_id"),
        Index("idx_run_metrics_type", "measurement_type_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    measurement_type_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("measurement_types.id", ondelete="CASCADE"),
        nullable=False,
    )
    value_numeric: Mapped[float | None] = mapped_column(Float, nullable=True)
    value_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    value_json: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    run_metadata: Mapped[Any | None] = mapped_column("metadata", JSONB, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(
        "created_at",
        TIMESTAMP(timezone=True),
        nullable=True,
        server_default=text("CURRENT_TIMESTAMP"),
    )


class AuditLog(Base):
    """Append-only audit log; the application role holds no UPDATE or DELETE on it.

    Attributes:
        id: Auto-incrementing BigInteger primary key.
        event_time: Timestamp of the event (server default).
        actor: Identifier of who performed the action.
        action: Type of action, documented by the AuditAction string enum.
        target_type: Type of entity affected (e.g., 'measurement', 'run').
        target_id: ID of the affected entity.
        before_json: State before the change (for updates/deletes).
        after_json: State after the change (for creates/updates).
        request_id: Request correlation ID for tracing.
        ip_address: Client IP address.
        user_agent: Client user agent string.
        workspace_id: Nullable workspace owner; null identifies a global event.
        idempotency_key: Deterministic identity for a replayable worker event.
    """

    __tablename__ = "audit_logs"
    __table_args__ = (Index("idx_audit_logs_idempotency_key", "idempotency_key"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    event_time: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    actor: Mapped[str] = mapped_column(String(255), nullable=False)
    action: Mapped[str] = mapped_column(String(50), nullable=False)
    target_type: Mapped[str] = mapped_column(String(50), nullable=False)
    target_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    before_json: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    after_json: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(45), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(255), nullable=True)
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=True,
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(160), nullable=True)


class AuditIdempotencyKey(Base):
    """Global reservation for one replayable audit event.

    PostgreSQL cannot enforce a key-only unique index across the ``audit_logs``
    partitions, so this non-partitioned table holds the key instead.

    Attributes:
        idempotency_key: Deterministic logical event identity.
        created_at: Database timestamp at which the key was first reserved.
    """

    __tablename__ = "audit_idempotency_keys"

    idempotency_key: Mapped[str] = mapped_column(String(160), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )


class RunEvent(Base):
    """Time-stamped events within a run (inoculation, induction, harvest, etc.).

    Attributes:
        id: Primary key UUID, auto-generated.
        run_id: Reference to parent run.
        event_type: Type of event (inoculation, induction, feed_start, etc.).
        event_ts_utc: Event timestamp in UTC.
        event_ts_raw: Original timestamp string from source.
        time_source: Source of time data (controller, historian, export, manual,
            projected from the run origin).
        timezone: IANA timezone for this event.
        description: Event description.
        event_metadata: JSONB for flexible metadata.
        created_at: Timestamp of record creation.
        created_by: Actor who created this event.
    """

    __tablename__ = "run_events"
    __table_args__ = (
        Index("idx_run_events_event_ts", "event_ts_utc"),
        Index("idx_run_events_run_id", "run_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("runs.id", ondelete="CASCADE"), nullable=False
    )
    event_type: Mapped[str] = mapped_column(String(50), nullable=False)
    event_ts_utc: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    event_ts_raw: Mapped[str | None] = mapped_column(String(100), nullable=True)
    time_source: Mapped[str] = mapped_column(String(20), nullable=False, server_default="export")
    timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    event_metadata: Mapped[Any | None] = mapped_column("metadata", JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        "created_at",
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    created_by: Mapped[str | None] = mapped_column(String(255), nullable=True)


class ProcessPhase(Base):
    """User-defined run interval (batch, feed, induction, production, harvest).

    Attributes:
        id: Primary key UUID.
        run_id: Reference to the run the phase belongs to.
        phase_type: Phase category or label.
        start_event_id: Optional run event that anchors the phase start.
        end_event_id: Optional run event that anchors the phase end.
        start_ts_utc: Optional absolute start timestamp in UTC.
        end_ts_utc: Optional absolute end timestamp in UTC.
        start_time_hours: Optional relative phase start time in hours.
        end_time_hours: Optional relative phase end time in hours.
        description: Optional phase notes.
        phase_metadata: JSONB for method/source-specific phase details.
        created_at: Record creation timestamp.
        updated_at: Record last-modified timestamp.
    """

    __tablename__ = "process_phases"
    __table_args__ = (
        CheckConstraint(
            "start_event_id IS NOT NULL OR start_ts_utc IS NOT NULL "
            "OR start_time_hours IS NOT NULL",
            name="chk_process_phases_start_anchor",
        ),
        CheckConstraint(
            "end_ts_utc IS NULL OR start_ts_utc IS NULL OR end_ts_utc >= start_ts_utc",
            name="chk_process_phases_ts_order",
        ),
        CheckConstraint(
            "end_time_hours IS NULL OR start_time_hours IS NULL "
            "OR end_time_hours >= start_time_hours",
            name="chk_process_phases_time_order",
        ),
        Index("idx_process_phases_run_type", "run_id", "phase_type"),
        Index("idx_process_phases_start_event_id", "start_event_id"),
        Index("idx_process_phases_end_event_id", "end_event_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("runs.id", ondelete="CASCADE"), nullable=False
    )
    phase_type: Mapped[str] = mapped_column(String(50), nullable=False)
    start_event_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("run_events.id"), nullable=True
    )
    end_event_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("run_events.id"), nullable=True
    )
    start_ts_utc: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    end_ts_utc: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    start_time_hours: Mapped[float | None] = mapped_column(Float, nullable=True)
    end_time_hours: Mapped[float | None] = mapped_column(Float, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    phase_metadata: Mapped[Any | None] = mapped_column("metadata", JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        "created_at",
        TIMESTAMP(timezone=False),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        "updated_at",
        TIMESTAMP(timezone=False),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
        onupdate=text("CURRENT_TIMESTAMP"),
    )


class DataSourceKind(StrEnum):
    """Which pipeline owns a data source's rows; set at creation and never changed."""

    TIMESERIES = "timeseries"
    ASSAY = "assay"


class DataSourceOriginProvenance(StrEnum):
    """Coded source-local time frame retained with source interpretation."""

    RELATIVE_FRAME = "relative_frame"


class DataSource(Base):
    """Tracks data origins for a run (CSV uploads, API imports, historian, LIMS).

    Attributes:
        id: Primary key UUID, auto-generated.
        workspace_id: Required direct workspace owner.
        run_id: Reference to parent run.
        uploaded_file_id: Optional reference to uploaded file.
        source_type: Type of source (csv_upload, api_import, historian, lims).
        source_kind: Which pipeline owns the rows (timeseries, assay).
        interpretation_timezone: Declared IANA zone used for naive timestamps.
        timestamp_policy: Enumerated timestamp grammar and DST policy identifier.
        parser_version: Parser implementation identifier.
        interpretation_options: Canonical JSON of a parser family's decoding options.
        interpretation_fingerprint: Database-generated hash of the interpretation.
        origin_provenance: Coded provenance when source time stays in a relative frame.
        source_name: Name/identifier of the source.
        checksum: SHA256 checksum of source data.
        ingested_at: Timestamp when data was ingested.
        source_metadata: JSONB for flexible metadata.
        created_at: Timestamp of record creation.
    """

    __tablename__ = "data_sources"
    __table_args__ = (
        CheckConstraint(
            "source_kind IN (%s)" % ", ".join(f"'{kind}'" for kind in DataSourceKind),
            name="chk_data_sources_source_kind",
        ),
        CheckConstraint(
            "origin_provenance IS NULL OR origin_provenance = 'relative_frame'",
            name="chk_data_sources_origin_provenance",
        ),
        CheckConstraint(
            "interpretation_options IS NULL "
            "OR jsonb_typeof(interpretation_options::jsonb) = 'object'",
            name="chk_data_sources_interpretation_options",
        ),
        Index(
            "ix_data_sources_run_checksum_interpretation",
            "run_id",
            "checksum",
            "interpretation_fingerprint",
            unique=True,
            postgresql_where=text("checksum IS NOT NULL"),
        ),
        UniqueConstraint("id", "workspace_id", name="uq_data_sources_id_workspace"),
        UniqueConstraint("id", "run_id", "workspace_id", name="uq_data_sources_id_run_workspace"),
        Index("idx_data_sources_workspace_created", "workspace_id", "created_at"),
        Index("idx_data_sources_run_id", "run_id"),
        ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="data_sources_run_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["uploaded_file_id", "workspace_id"],
            ["uploaded_files.id", "uploaded_files.workspace_id"],
            name="data_sources_uploaded_file_id_fkey",
            ondelete="SET NULL",
            info={"postgresql_set_null_columns": ("uploaded_file_id",)},
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    uploaded_file_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
    )
    source_type: Mapped[str] = mapped_column(String(50), nullable=False)
    source_kind: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text(f"'{DataSourceKind.TIMESERIES}'"),
    )
    interpretation_timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    timestamp_policy: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        server_default=text("'strict_iso8601_v1'"),
    )
    parser_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        server_default=text("'fermplot_csv_v2'"),
    )
    interpretation_options: Mapped[str | None] = mapped_column(Text, nullable=True)
    interpretation_fingerprint: Mapped[str] = mapped_column(
        String(64),
        Computed(
            "encode(digest("
            "source_kind || chr(31) || "
            "COALESCE(interpretation_timezone, '') || chr(31) || "
            "timestamp_policy || chr(31) || parser_version || "
            "COALESCE(chr(31) || interpretation_options, ''), "
            "'sha256'), 'hex')",
            persisted=True,
        ),
        nullable=False,
    )
    origin_provenance: Mapped[str | None] = mapped_column(String(32), nullable=True)
    source_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    checksum: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ingested_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    source_metadata: Mapped[Any | None] = mapped_column("metadata", JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        "created_at",
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )


class Acquisition(Base):
    """A recorded observation stream with immutable native coordinates and ownership.

    Identity evidence does not approve a metric, unit conversion or scientific method.

    Attributes:
        id: Stable stream UUID.
        workspace_id: Required direct workspace owner.
        run_id: Run that owns the stream.
        source_kind: Native source pipeline, timeseries or assay.
        native_origin: Versioned description of the original coordinate frame.
        identity_status: Recorded or proved historical stream identity.
        instrument_label: Explicit instrument label, when supplied.
        channel_label: Explicit scientific channel label, when supplied.
        technical_replicate_label: Explicit technical replicate label, when supplied.
        created_at: Timestamp at which the identity was recorded.
    """

    __tablename__ = "acquisitions"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", "run_id", name="uq_acquisitions_id_workspace_run"),
        ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="acquisitions_run_id_fkey",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "source_kind IN ('timeseries', 'assay')", name="chk_acquisitions_source_kind"
        ),
        CheckConstraint(
            "identity_status IN ('recorded', 'legacy_proven')",
            name="chk_acquisitions_identity_status",
        ),
        CheckConstraint(
            "(jsonb_typeof(native_origin) = 'object' "
            "AND native_origin->'schema_version' = '1'::jsonb "
            "AND native_origin->>'kind' IN "
            "('absolute_utc', 'source_relative', 'sample_collection', 'manual_entry')) IS TRUE",
            name="chk_acquisitions_native_origin",
        ),
        Index("idx_acquisitions_workspace_run", "workspace_id", "run_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    source_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    native_origin: Mapped[Any] = mapped_column(JSONB, nullable=False)
    identity_status: Mapped[str] = mapped_column(String(20), nullable=False)
    instrument_label: Mapped[str | None] = mapped_column(String(255), nullable=True)
    channel_label: Mapped[str | None] = mapped_column(String(255), nullable=True)
    technical_replicate_label: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class AcquisitionSourceSegment(Base):
    """An immutable assignment of a complete parsed source channel to one acquisition.

    Multiple segments share an acquisition only through an explicit declared mapping.

    Attributes:
        id: Stable source-segment UUID.
        workspace_id: Required direct workspace owner.
        run_id: Run shared by the source and acquisition.
        acquisition_id: Acquisition to which the channel belongs.
        data_source_id: Source whose interpretation produced the channel.
        channel_key: Persisted parser column token or the long-assay result channel.
        channel_kind: Parser column or long-format assay results.
        mapping_policy: New channel identity or explicitly declared segment association.
        segment_metadata: Versioned whole-channel parser provenance.
        created_at: Timestamp at which the assignment was recorded.
    """

    __tablename__ = "acquisition_source_segments"
    __table_args__ = (
        UniqueConstraint(
            "data_source_id",
            "channel_kind",
            "channel_key",
            name="uq_acquisition_segments_source_channel",
        ),
        UniqueConstraint("id", "acquisition_id", name="uq_acquisition_segments_id_acquisition"),
        UniqueConstraint(
            "id", "acquisition_id", "data_source_id", name="uq_acquisition_segments_id_source"
        ),
        ForeignKeyConstraint(
            ["acquisition_id", "workspace_id", "run_id"],
            ["acquisitions.id", "acquisitions.workspace_id", "acquisitions.run_id"],
            name="acquisition_source_segments_acquisition_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["data_source_id", "workspace_id"],
            ["data_sources.id", "data_sources.workspace_id"],
            name="acquisition_source_segments_data_source_id_fkey",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "channel_kind IN ('parser_column', 'assay_results')",
            name="chk_acquisition_segments_channel_kind",
        ),
        CheckConstraint("length(channel_key) > 0", name="chk_acquisition_segments_channel_key"),
        CheckConstraint(
            "mapping_policy IN ('new_channel', 'explicit_segment')",
            name="chk_acquisition_segments_mapping_policy",
        ),
        CheckConstraint(
            "(jsonb_typeof(segment_metadata) = 'object' "
            "AND segment_metadata->'schema_version' = '1'::jsonb "
            "AND segment_metadata->>'kind' = 'whole_channel') IS TRUE",
            name="chk_acquisition_segments_metadata",
        ),
        Index("idx_acquisition_segments_acquisition_id", "acquisition_id"),
        Index(
            "uq_acquisition_segments_new_channel",
            "acquisition_id",
            unique=True,
            postgresql_where=text("mapping_policy = 'new_channel'"),
        ),
        Index("idx_acquisition_segments_workspace_run", "workspace_id", "run_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    acquisition_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    data_source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    channel_key: Mapped[str] = mapped_column(String(255), nullable=False)
    channel_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    mapping_policy: Mapped[str] = mapped_column(String(20), nullable=False)
    segment_metadata: Mapped[Any] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class IngestionJob(Base):
    """Tracks a single ingestion pipeline execution for a data source.

    Attributes:
        id: Primary key UUID.
        data_source_id: Reference to the data source being ingested.
        status: Job status (pending, running, completed, failed, superseded, dead_letter).
        current_step: Current pipeline step (intake, parse, normalize, validate, curate).
        step_details: Per-step status, timing, and row counts.
        error_message: Human-readable error summary on failure.
        error_detail: Structured error detail on failure.
        job_attempt: Number of worker claims attempted for this job.
        lease_owner: Identity of the worker holding the committed lease.
        lease_token: Identity of the attempt holding the lease; every fenced
            write matches it so a reclaimed job cannot accept a stale attempt.
        claimed_at: Time the current attempt was claimed.
        lease_expires_at: Time after which another worker may recover the job.
        heartbeat_at: Most recent independently committed lease renewal.
        available_at: Earliest time the job may be claimed.
        max_attempts: Automatic attempt ceiling before dead-lettering.
        terminal_failure: Whether automatic claims are permanently disabled.
        failure_kind: Permanent, transient, expired-lease, or exhausted category.
        last_error_at: Most recent worker failure timestamp.
        last_error_type: Exception class name from the latest failure.
        last_error_message: Human-readable latest failure message.
        actor: Authenticated user/API key that triggered the job.
        started_at: When the job began execution.
        completed_at: When the job finished (success or failure).
        created_at: Record creation timestamp.
        updated_at: Record last-modified timestamp.
    """

    __tablename__ = "ingestion_jobs"
    __table_args__ = (
        CheckConstraint(
            "job_attempt >= 0 AND max_attempts > 0",
            name="chk_ingestion_jobs_attempts_nonnegative",
        ),
        CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'failed', 'superseded', 'dead_letter')",
            name="chk_ingestion_jobs_status",
        ),
        CheckConstraint(
            "(lease_owner IS NULL) = (lease_token IS NULL)"
            " AND (lease_owner IS NULL) = (lease_expires_at IS NULL)"
            " AND (lease_owner IS NULL) = (heartbeat_at IS NULL)",
            name="chk_ingestion_jobs_lease_fields_together",
        ),
        CheckConstraint(
            "status NOT IN ('completed', 'failed', 'dead_letter') OR completed_at IS NOT NULL",
            name="chk_ingestion_jobs_terminal_completed_at",
        ),
        Index("idx_ingestion_jobs_claim", "status", "available_at", "created_at"),
        UniqueConstraint("id", "data_source_id", name="uq_ingestion_jobs_id_source"),
        Index("idx_ingestion_jobs_ds", "data_source_id"),
        Index("idx_ingestion_jobs_status", "status"),
        Index(
            "uq_ingestion_jobs_active_source",
            "data_source_id",
            unique=True,
            postgresql_where=text("status IN ('pending', 'running')"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    data_source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("data_sources.id", ondelete="CASCADE"),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="pending")
    current_step: Mapped[str | None] = mapped_column(String(20), nullable=True)
    step_details: Mapped[Any | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_detail: Mapped[Any | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    job_attempt: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    lease_owner: Mapped[str | None] = mapped_column(String(255), nullable=True)
    lease_token: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    heartbeat_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    available_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="5")
    terminal_failure: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    failure_kind: Mapped[str | None] = mapped_column(String(30), nullable=True)
    last_error_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    last_error_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    last_error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    actor: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        "created_at",
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        "updated_at",
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
        onupdate=text("CURRENT_TIMESTAMP"),
    )

    @hybrid_method
    def attempts_exhausted(self, code: str | None = None) -> bool:
        """Return whether the job has used its attempts, after a failure with ``code`` if given."""
        ceiling = ingestion_attempt_ceiling(code)
        return (self.job_attempt or 0) >= min(ceiling, self.max_attempts or ceiling)

    @attempts_exhausted.expression
    def attempts_exhausted(cls, code: str | None = None):
        """Return the SQL form of the attempt ceiling check."""
        return cls.job_attempt >= func.least(cls.max_attempts, ingestion_attempt_ceiling(code))


guard_state_column(IngestionJob.status, INGESTION_JOB)
guard_state_column(UploadedFile.status, UPLOADED_FILE)


class MetricMapping(Base):
    """Persisted column-to-metric resolution for a data source.

    Attributes:
        id: Primary key UUID.
        data_source_id: Reference to the data source.
        column_name: Original CSV column header.
        measurement_type_id: Resolved metric type.
        unit_id: Resolved unit (nullable).
        unit_resolution: Persisted resolution state of the unit this mapping carries.
        unit_symbol_raw: Unit text the column header supplied, as supplied.
        resolution_method: How the mapping was resolved
            (exact, fuzzy, auto_created, manual, fallback).
        confidence: Resolution confidence score (0-100).
        candidates_json: Alternative candidates considered during resolution.
        is_confirmed: Whether a user has confirmed this mapping.
        created_at: Record creation timestamp.
        updated_at: Record last-modified timestamp.
    """

    __tablename__ = "metric_mappings"
    __table_args__ = (
        UniqueConstraint("data_source_id", "column_name", name="uq_metric_mapping_ds_col"),
        CheckConstraint(
            unit_resolution_check("unit_resolution", MAPPING_UNIT_RESOLUTION_STATES),
            name="chk_metric_mappings_unit_resolution",
        ),
        CheckConstraint(
            f"({unit_resolution_check('unit_resolution', MAPPING_UNIT_BEARING_STATES)})"
            " = (unit_id IS NOT NULL)",
            name="chk_metric_mappings_unit_resolution_unit",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    data_source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("data_sources.id", ondelete="CASCADE"),
        nullable=False,
    )
    column_name: Mapped[str] = mapped_column(String(255), nullable=False)
    measurement_type_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("measurement_types.id"),
        nullable=True,
    )
    unit_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("units.id"), nullable=True
    )
    unit_resolution: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=UnitResolutionState.ABSENT.value,
        server_default="absent",
    )
    unit_symbol_raw: Mapped[str | None] = mapped_column(String(50), nullable=True)
    resolution_method: Mapped[str] = mapped_column(String(20), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, server_default="0")
    candidates_json: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    is_confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(
        "created_at",
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        "updated_at",
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
        onupdate=text("CURRENT_TIMESTAMP"),
    )


class MeasurementRaw(Base):
    """Raw parsed measurement data before metric resolution.

    Attributes:
        id: Primary key UUID.
        job_id: Reference to the ingestion job.
        data_source_id: Reference to the data source.
        acquisition_id: Recorded stream, or NULL for unresolved legacy lineage.
        acquisition_source_segment_id: Source channel supplying this row.
        row_index: Row position in the source CSV.
        column_name: Persisted parser column token, including parser duplicate suffixes.
        time_raw: Original time string from CSV.
        time_hours: Parsed time in hours.
        ts_utc: Parsed absolute timestamp in UTC.
        value_raw: Original value string from CSV.
        value_numeric: Parsed numeric value, present exactly when value_condition is finite.
        value_condition: What the source reported for the value (``ValueCondition``).
        unit_raw: Unit string extracted from column header.
        raw_metadata: Additional raw parsing metadata.
        created_at: Record creation timestamp.
    """

    __tablename__ = "measurements_raw"
    __table_args__ = (
        CheckConstraint(
            no_infinity_check("time_hours", nullable=True),
            name="chk_measurements_raw_time_hours_not_infinite",
        ),
        CheckConstraint(
            no_infinity_check("value_numeric", nullable=True),
            name="chk_measurements_raw_value_numeric_not_infinite",
        ),
        *value_condition_checks("measurements_raw"),
        Index("idx_raw_job_id", "job_id"),
        Index("idx_raw_data_source_id", "data_source_id"),
        Index("idx_raw_ds_col_time", "data_source_id", "column_name", "time_hours"),
        Index("idx_raw_ds_col_row", "data_source_id", "column_name", "row_index"),
        Index(
            "uq_measurements_raw_generation_row",
            "job_id",
            "row_index",
            "column_name",
            unique=True,
        ),
        ForeignKeyConstraint(
            ["acquisition_source_segment_id", "acquisition_id"],
            ["acquisition_source_segments.id", "acquisition_source_segments.acquisition_id"],
            name="measurements_raw_acquisition_source_segment_id_fkey",
            deferrable=True,
            initially="IMMEDIATE",
        ),
        CheckConstraint(
            "(acquisition_id IS NULL) = (acquisition_source_segment_id IS NULL)",
            name="chk_measurements_raw_acquisition_pair",
        ),
        Index("idx_raw_acquisition_id", "acquisition_id"),
        Index("idx_raw_acquisition_source_segment_id", "acquisition_source_segment_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ingestion_jobs.id", ondelete="CASCADE"),
        nullable=False,
    )
    data_source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("data_sources.id", ondelete="CASCADE"),
        nullable=False,
    )
    row_index: Mapped[int] = mapped_column(Integer, nullable=False)
    acquisition_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("acquisitions.id"), nullable=True
    )
    acquisition_source_segment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    column_name: Mapped[str] = mapped_column(String(255), nullable=False)
    time_raw: Mapped[str | None] = mapped_column(String(100), nullable=True)
    time_hours: Mapped[float | None] = mapped_column(Float, nullable=True)
    ts_utc: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    value_raw: Mapped[str | None] = mapped_column(String(500), nullable=True)
    value_numeric: Mapped[float | None] = mapped_column(Float, nullable=True)
    value_condition: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=ValueCondition.FINITE.value
    )
    unit_raw: Mapped[str | None] = mapped_column(String(50), nullable=True)
    raw_metadata: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        "created_at",
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )


class MeasurementNormalized(Base):
    """Normalized measurement data with resolved metrics and validation.

    The locked quality vocabulary is defined in
    ``docs/contracts/measurement-rw.md`` and must stay aligned with the
    ingestion pipeline and database constraints.

    Attributes:
        id: Primary key UUID.
        raw_measurement_id: Reference to the raw measurement.
        job_id: Reference to the ingestion job.
        data_source_id: Reference to the data source.
        acquisition_id: Recorded stream inherited from the raw row.
        acquisition_source_segment_id: Source channel inherited from the raw row.
        measurement_type_id: Resolved measurement type.
        measurement_type_version: Metric definition version used to normalize the row.
        metric_mapping_id: Reference to the metric mapping used.
        time_hours: Time in hours (from raw).
        ts_utc: Absolute timestamp in UTC.
        ts_raw: Original timestamp string.
        time_source: Source of time data.
        timezone: IANA timezone.
        unit_id: Resolved unit.
        unit_resolution: Persisted unit-resolution state behind this row's units.
        original_unit_id: Source unit captured before normalization, never a substituted default.
        value_numeric: Numeric value.
        original_value: Numeric value captured before normalization.
        value_text: Text value for non-numeric data.
        value_condition: Source value condition inherited from the raw row.
        quality: Locked quality indicator (`good`, `suspect`, `bad`) per
            ``docs/contracts/measurement-rw.md``.
        validation_flags: Validation results from the validate step.
        norm_metadata: Additional normalization metadata.
        created_at: Record creation timestamp.
    """

    __tablename__ = "measurements_normalized"
    __table_args__ = (
        CheckConstraint(
            "quality IN ('good','suspect','bad')",
            name="chk_measurements_normalized_quality",
        ),
        CheckConstraint(
            unit_resolution_check("unit_resolution"),
            name="chk_measurements_normalized_unit_resolution",
        ),
        CheckConstraint(
            "fermplot_validation_flags_are_valid(validation_flags)",
            name="chk_measurements_normalized_validation_flags",
        ),
        CheckConstraint(
            no_infinity_check("time_hours", nullable=False),
            name="chk_measurements_normalized_time_hours_not_infinite",
        ),
        CheckConstraint(
            no_infinity_check("value_numeric", nullable=True),
            name="chk_measurements_normalized_value_numeric_not_infinite",
        ),
        *value_condition_checks("measurements_normalized"),
        Index(
            "idx_measurements_normalized_catalogue_fingerprint",
            text("((norm_metadata -> 'scientific_unit_evidence') ->> 'catalogue_fingerprint')"),
            postgresql_where=text(
                "((norm_metadata -> 'scientific_unit_evidence') ->> 'catalogue_fingerprint') "
                "IS NOT NULL"
            ),
        ),
        Index(
            "idx_norm_source_catalogue_fingerprint",
            "data_source_id",
            text("((norm_metadata -> 'scientific_unit_evidence') ->> 'catalogue_fingerprint')"),
            postgresql_where=text(
                "((norm_metadata -> 'scientific_unit_evidence') ->> 'catalogue_fingerprint') "
                "IS NOT NULL"
            ),
        ),
        Index("idx_norm_job_id", "job_id"),
        Index("idx_norm_data_source_id", "data_source_id"),
        Index("idx_norm_raw_id", "raw_measurement_id"),
        Index("idx_norm_type_time", "measurement_type_id", "time_hours"),
        Index(
            "uq_measurements_normalized_generation_raw",
            "job_id",
            "raw_measurement_id",
            unique=True,
        ),
        ForeignKeyConstraint(
            ["acquisition_source_segment_id", "acquisition_id"],
            ["acquisition_source_segments.id", "acquisition_source_segments.acquisition_id"],
            name="measurements_normalized_acquisition_source_segment_id_fkey",
            deferrable=True,
            initially="IMMEDIATE",
        ),
        CheckConstraint(
            "(acquisition_id IS NULL) = (acquisition_source_segment_id IS NULL)",
            name="chk_measurements_normalized_acquisition_pair",
        ),
        Index("idx_norm_acquisition_id", "acquisition_id"),
        Index("idx_norm_acquisition_source_segment_id", "acquisition_source_segment_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    raw_measurement_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("measurements_raw.id", ondelete="CASCADE"),
        nullable=False,
    )
    acquisition_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("acquisitions.id"), nullable=True
    )
    acquisition_source_segment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ingestion_jobs.id", ondelete="CASCADE"),
        nullable=False,
    )
    data_source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("data_sources.id", ondelete="CASCADE"),
        nullable=False,
    )
    measurement_type_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("measurement_types.id"),
        nullable=False,
    )
    measurement_type_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    metric_mapping_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("metric_mappings.id", ondelete="SET NULL"),
        nullable=True,
    )
    time_hours: Mapped[float] = mapped_column(Float, nullable=False)
    ts_utc: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    ts_raw: Mapped[str | None] = mapped_column(String(100), nullable=True)
    time_source: Mapped[str] = mapped_column(String(20), nullable=False, server_default="export")
    timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    unit_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("units.id"), nullable=True
    )
    unit_resolution: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=UnitResolutionState.ABSENT.value,
        server_default="absent",
    )
    original_unit_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("units.id", name="fk_measurements_normalized_original_unit_id_units"),
        nullable=True,
    )
    value_numeric: Mapped[float | None] = mapped_column(Float, nullable=True)
    original_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    value_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    value_condition: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=ValueCondition.FINITE.value
    )
    quality: Mapped[str] = mapped_column(String(20), nullable=False, server_default="good")
    validation_flags: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    norm_metadata: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        "created_at",
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )

    @validates("quality")
    def _validate_quality(self, key, value):
        return validate_quality_value(value)

    @validates("validation_flags")
    def _validate_validation_flags(self, key, value):
        return validate_validation_flags(value)


class Sample(Base):
    """Offline or at-line sample collected during a run, before assay results are produced.

    Attributes:
        id: Primary key UUID.
        run_id: Reference to the run the sample belongs to.
        data_source_id: Optional source import or file that supplied the sample.
        sample_code: Stable sample identifier within a run.
        sample_name: Optional display name.
        sample_time_hours: Relative sample time in hours.
        sample_ts_utc: Absolute sample timestamp in UTC.
        sample_ts_raw: Raw timestamp string from the source.
        timezone: IANA timezone used to interpret the raw timestamp.
        time_source: Source of time data (manual, export, lims, unknown).
        source_type: Origin of the sample record (manual, lims, csv_upload).
        run_event_id: Optional event anchor associated with this sample.
        phase_label: Optional phase name until ProcessPhase lands.
        sample_metadata: JSONB for method/source-specific sample details.
        ingestion_job_id: Historical first-import provenance; associations own generation lineage.
        created_at: Record creation timestamp.
        updated_at: Record last-modified timestamp.
    """

    __tablename__ = "samples"
    __table_args__ = (
        UniqueConstraint("run_id", "sample_code", name="uq_samples_run_code"),
        Index("idx_samples_run_time", "run_id", "sample_time_hours"),
        Index("idx_samples_data_source_id", "data_source_id"),
        Index("idx_samples_ingestion_job_id", "ingestion_job_id"),
        Index(
            "uq_samples_generation_code",
            "ingestion_job_id",
            "sample_code",
            unique=True,
            postgresql_where=text("ingestion_job_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("runs.id", ondelete="CASCADE"), nullable=False
    )
    data_source_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("data_sources.id", ondelete="SET NULL"), nullable=True
    )
    ingestion_job_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ingestion_jobs.id", ondelete="SET NULL"),
        nullable=True,
    )
    sample_code: Mapped[str] = mapped_column(String(100), nullable=False)
    sample_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    sample_time_hours: Mapped[float | None] = mapped_column(Float, nullable=True)
    sample_ts_utc: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    sample_ts_raw: Mapped[str | None] = mapped_column(String(100), nullable=True)
    timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    time_source: Mapped[str] = mapped_column(String(20), nullable=False, server_default="manual")
    source_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    run_event_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("run_events.id", ondelete="SET NULL"), nullable=True
    )
    phase_label: Mapped[str | None] = mapped_column(String(100), nullable=True)
    sample_metadata: Mapped[Any | None] = mapped_column("metadata", JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        "created_at",
        TIMESTAMP(timezone=False),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        "updated_at",
        TIMESTAMP(timezone=False),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
        onupdate=text("CURRENT_TIMESTAMP"),
    )


class SampleImport(Base):
    """Source generation association for a stable run-scoped physical sample.

    Attributes:
        sample_id: Stable physical sample identity.
        ingestion_job_id: Import generation that reported this sample.
        data_source_id: Source associated with the import generation.
    """

    __tablename__ = "sample_imports"
    __table_args__ = (
        Index("idx_sample_imports_ingestion_job_id", "ingestion_job_id"),
        Index("idx_sample_imports_data_source_id", "data_source_id"),
    )

    sample_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("samples.id", ondelete="CASCADE"), primary_key=True
    )
    ingestion_job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ingestion_jobs.id", ondelete="CASCADE"), primary_key=True
    )
    data_source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False
    )


class AssayResult(Base):
    """One measured output for a sample, linked to its ``MeasurementType`` and metric version.

    Attributes:
        id: Primary key UUID.
        sample_id: Reference to the source sample.
        run_id: Denormalized run reference for efficient run-scoped reads.
        data_source_id: Optional source import or file that supplied the result.
        acquisition_id: Recorded stream, or NULL for unresolved legacy lineage.
        acquisition_source_segment_id: Source channel, absent for a manual result.
        observation_origin: Stable source/sample/analyte or manual-entry identity.
        measurement_type_id: Canonical metric identity.
        measurement_type_version: Metric definition version used for the result.
        unit_id: Optional unit identity, as reported.
        canonical_unit_id: The analyte's canonical unit, set whenever a canonical value is.
        measurement_id: Optional curated measurement materialization.
        value_numeric: Numeric assay value, as reported.
        canonical_value_numeric: The value in the analyte's canonical unit, or NULL when
            no conversion is defined.
        value_text: Text assay value.
        value_json: Structured assay value.
        method: Analytical method or instrument family.
        preparation: Sample preparation notes.
        dilution_factor: Dilution factor applied before reporting.
        quality: Locked quality indicator (`good`, `suspect`, `bad`).
        validation_flags: Validation results for the reported value.
        result_metadata: JSONB for assay-specific metadata.
        ingestion_job_id: Direct ingestion generation lineage for replay cleanup.
        created_at: Record creation timestamp.
        updated_at: Record last-modified timestamp.
    """

    __tablename__ = "assay_results"
    __table_args__ = (
        CheckConstraint(
            "quality IN ('good','suspect','bad')",
            name="chk_assay_results_quality",
        ),
        CheckConstraint(
            "(canonical_value_numeric IS NULL) = (canonical_unit_id IS NULL)",
            name="chk_assay_results_canonical_pair",
        ),
        CheckConstraint(
            "fermplot_validation_flags_are_valid(validation_flags)",
            name="chk_assay_results_validation_flags",
        ),
        Index("idx_assay_results_sample_id", "sample_id"),
        Index("idx_assay_results_run_type", "run_id", "measurement_type_id"),
        Index("idx_assay_results_measurement_id", "measurement_id"),
        Index("idx_assay_results_ingestion_job_id", "ingestion_job_id"),
        Index(
            "uq_assay_results_generation_identity",
            "ingestion_job_id",
            "sample_id",
            "measurement_type_id",
            unique=True,
            postgresql_where=text("ingestion_job_id IS NOT NULL"),
        ),
        ForeignKeyConstraint(
            ["acquisition_source_segment_id", "acquisition_id"],
            ["acquisition_source_segments.id", "acquisition_source_segments.acquisition_id"],
            name="assay_results_acquisition_source_segment_id_fkey",
            deferrable=True,
            initially="IMMEDIATE",
        ),
        CheckConstraint(
            "acquisition_id IS NULL OR observation_origin IS NOT NULL",
            name="chk_assay_results_acquisition_origin",
        ),
        Index("idx_assay_results_acquisition_id", "acquisition_id"),
        Index("idx_assay_results_acquisition_source_segment_id", "acquisition_source_segment_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    sample_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("samples.id", ondelete="CASCADE"), nullable=False
    )
    acquisition_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("acquisitions.id"), nullable=True
    )
    acquisition_source_segment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    observation_origin: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("runs.id", ondelete="CASCADE"), nullable=False
    )
    data_source_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("data_sources.id", ondelete="SET NULL"), nullable=True
    )
    ingestion_job_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ingestion_jobs.id", ondelete="SET NULL"),
        nullable=True,
    )
    measurement_type_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("measurement_types.id"), nullable=False
    )
    measurement_type_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    unit_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("units.id"), nullable=True
    )
    canonical_unit_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("units.id", name="fk_assay_results_canonical_unit_id_units"),
        nullable=True,
    )
    measurement_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("measurements.id", ondelete="SET NULL"), nullable=True
    )
    value_numeric: Mapped[float | None] = mapped_column(Float, nullable=True)
    canonical_value_numeric: Mapped[float | None] = mapped_column(Float, nullable=True)
    value_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    value_json: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    method: Mapped[str | None] = mapped_column(String(100), nullable=True)
    preparation: Mapped[str | None] = mapped_column(Text, nullable=True)
    dilution_factor: Mapped[float | None] = mapped_column(Float, nullable=True)
    quality: Mapped[str] = mapped_column(String(20), nullable=False, server_default="good")
    validation_flags: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    result_metadata: Mapped[Any | None] = mapped_column("metadata", JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        "created_at",
        TIMESTAMP(timezone=False),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        "updated_at",
        TIMESTAMP(timezone=False),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
        onupdate=text("CURRENT_TIMESTAMP"),
    )

    @validates("quality")
    def _validate_quality(self, key, value):
        return validate_quality_value(value)

    @validates("validation_flags")
    def _validate_validation_flags(self, key, value):
        return validate_validation_flags(value)


class CorpusLoad(Base):
    """Workspace-owned ledger for one canonical synthetic corpus load."""

    __tablename__ = "corpus_loads"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','running','limited','completed','failed')",
            name="chk_corpus_loads_status",
        ),
        UniqueConstraint("id", "workspace_id", name="uq_corpus_loads_id_workspace"),
        UniqueConstraint(
            "workspace_id",
            "corpus_name",
            name="uq_corpus_loads_workspace_name",
        ),
        Index("idx_corpus_loads_workspace_created", "workspace_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    corpus_name: Mapped[str] = mapped_column(String(255), nullable=False)
    corpus_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    manifest_schema_version: Mapped[int] = mapped_column(Integer, nullable=False)
    generator_revision: Mapped[str] = mapped_column(String(100), nullable=False)
    expected_run_count: Mapped[int] = mapped_column(Integer, nullable=False)
    expected_measurement_count: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    actor_label: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="pending")
    created_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    adopted_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    failed_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
        onupdate=text("CURRENT_TIMESTAMP"),
    )
    completed_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)


class CorpusLoadItem(Base):
    """Per-entry progress and adoption state for a corpus load."""

    __tablename__ = "corpus_load_items"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','running','completed','failed')",
            name="chk_corpus_load_items_status",
        ),
        CheckConstraint(
            "disposition IS NULL OR disposition IN ('created','adopted')",
            name="chk_corpus_load_items_disposition",
        ),
        UniqueConstraint(
            "corpus_load_id",
            "corpus_run_key",
            name="uq_corpus_load_items_load_key",
        ),
        UniqueConstraint("id", "workspace_id", name="uq_corpus_load_items_id_workspace"),
        ForeignKeyConstraint(
            ["corpus_load_id", "workspace_id"],
            ["corpus_loads.id", "corpus_loads.workspace_id"],
            name="corpus_load_items_load_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="corpus_load_items_run_id_fkey",
            ondelete="SET NULL",
            info={"postgresql_set_null_columns": ("run_id",)},
        ),
        Index("idx_corpus_load_items_workspace_status", "workspace_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    corpus_load_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    corpus_run_key: Mapped[str] = mapped_column(String(255), nullable=False)
    entry_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    csv_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    truth_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="pending")
    disposition: Mapped[str | None] = mapped_column(String(20), nullable=True)
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
        onupdate=text("CURRENT_TIMESTAMP"),
    )
