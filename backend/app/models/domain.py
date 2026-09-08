"""SQLAlchemy models defining the FermPlot database schema for bioprocess time-series data."""

from enum import StrEnum
from fractions import Fraction

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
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
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TIMESTAMP, UUID
from sqlalchemy.orm import relationship, validates
from sqlalchemy.sql import text

from app.models.base import Base
from app.core.exact_ratio import ratio_from_columns, ratio_to_columns
from app.core.quality import validate_quality_value, validate_validation_flags


def no_infinity_check(column: str, *, nullable: bool) -> str:
    """Build the CHECK expression that keeps an infinity out of a float8 measurement column (#649).

    NaN must stay admissible: ``docs/contracts/fixtures/run-data-bounded-selection.json``
    locks it as a stored "no reading" marker, and ``NaN <> 'Infinity'`` is true in PostgreSQL.
    """
    bounded = f"{column} <> 'Infinity'::float8 AND {column} <> '-Infinity'::float8"
    return f"{column} IS NULL OR ({bounded})" if nullable else bounded


def vocabulary_check(column: str, values: type[StrEnum]) -> str:
    """Build the CHECK expression restricting ``column`` to one string enum's members."""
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
    REPORT_EXPORT = "report_export"
    REPORT_PUBLICATION = "report_publication"
    RESPONSE_JOB = "response_job"
    RETAINED_STORAGE = "retained_storage"
    RUN = "run"
    RUN_EVENT = "run_event"
    SAMPLE = "sample"
    SCREENING_IMPORT = "screening_import"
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
# `incompatible` is a normalized row's record of a conversion that was refused; a mapping
# never holds it (docs/contracts/metric-identity.md, "Where the state is persisted").
MAPPING_UNIT_RESOLUTION_STATES = tuple(
    state for state in UNIT_RESOLUTION_STATES if state != UnitResolutionState.INCOMPATIBLE
)


def unit_resolution_check(
    column: str, states: tuple[str, ...] = UNIT_RESOLUTION_STATES
) -> str:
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

    id = Column(SmallInteger, primary_key=True, autoincrement=False)
    revision = Column(BigInteger, nullable=False)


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

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    symbol = Column(String(20), nullable=False, unique=True)
    name = Column(String(100), nullable=False)
    unit_type = Column(String(50), nullable=False)
    conversion_factor_numerator = Column(BigInteger, nullable=True)
    conversion_factor_denominator = Column(BigInteger, nullable=True)
    conversion_offset_numerator = Column(BigInteger, nullable=True)
    conversion_offset_denominator = Column(BigInteger, nullable=True)
    base_unit_id = Column(UUID(as_uuid=True), ForeignKey("units.id"), nullable=True)
    base_unit = relationship("Unit", remote_side=[id], back_populates="derived_units")
    derived_units = relationship("Unit", back_populates="base_unit")
    created_at = Column(
        "created_at",
        TIMESTAMP(timezone=True),
        nullable=True,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at = Column(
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
        self.conversion_factor_numerator, self.conversion_factor_denominator = (
            ratio_to_columns(ratio)
        )

    def set_conversion_offset(self, ratio: Fraction | None) -> None:
        """Store an exact offset in its two columns; None clears it."""
        self.conversion_offset_numerator, self.conversion_offset_denominator = (
            ratio_to_columns(ratio)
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

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    unit_id = Column(
        UUID(as_uuid=True),
        ForeignKey("units.id", ondelete="CASCADE"),
        nullable=False,
    )
    alias = Column(String(50), nullable=False, unique=True)
    unit = relationship("Unit")
    created_at = Column(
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
        name: Human-readable name (e.g., 'Dissolved Oxygen', 'pH', 'Temperature').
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

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    code = Column(String(50), nullable=False, unique=True)
    name = Column(String(100), nullable=False)
    description = Column(Text, nullable=True)
    default_unit_id = Column(UUID(as_uuid=True), ForeignKey("units.id"), nullable=True)
    data_type = Column(String(20), nullable=False, server_default="numeric")
    valid_range_min = Column(Numeric(15, 6), nullable=True)
    valid_range_max = Column(Numeric(15, 6), nullable=True)
    quality_rules = Column(JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"))
    metadata_schema = Column(JSONB, nullable=True)
    alternative_names = Column(JSONB, nullable=True, default=list)
    molar_mass = Column(Float, nullable=True)
    method = Column(String(100), nullable=True)
    basis = Column(String(100), nullable=True)
    wavelength = Column(Float, nullable=True)
    assay_type = Column(String(50), nullable=True)
    is_timeseries = Column(Boolean, nullable=False, server_default="true")
    measurement_category = Column(String(50), nullable=True)
    is_active = Column(Boolean, nullable=False, server_default="true")
    is_reviewed = Column(Boolean, nullable=False, server_default="true")
    analysis_role = Column(String(20), nullable=True)  # 'biomass', 'product', 'substrate', 'peak'
    current_version = Column(Integer, nullable=False, default=1, server_default="1")
    created_at = Column(
        "created_at",
        TIMESTAMP(timezone=True),
        nullable=True,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at = Column(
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

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    measurement_type_id = Column(
        UUID(as_uuid=True),
        ForeignKey("measurement_types.id", ondelete="CASCADE"),
        nullable=False,
    )
    version = Column(Integer, nullable=False)
    changed_by = Column(String(255), nullable=False)
    changed_at = Column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    snapshot = Column(JSONB, nullable=False)
    change_note = Column(Text, nullable=True)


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

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    slug = Column(String(100), nullable=False, unique=True)
    name = Column(String(255), nullable=False)
    status = Column(String(20), nullable=False, server_default="active")
    created_at = Column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at = Column(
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
        created_at: Timestamp of record creation.
        updated_at: Timestamp of last modification.
    """

    __tablename__ = "users"

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    email = Column(String(255), nullable=False, unique=True)
    display_name = Column(String(255), nullable=False)
    password_hash = Column(String(255), nullable=True)
    is_active = Column(Boolean, nullable=False, server_default="true")
    created_at = Column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at = Column(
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

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    name = Column(String(50), nullable=False, unique=True)
    description = Column(Text, nullable=True)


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

    user_id = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    role_id = Column(
        UUID(as_uuid=True),
        ForeignKey("roles.id", ondelete="CASCADE"),
        primary_key=True,
    )
    assigned_at = Column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    assigned_by = Column(UUID(as_uuid=True), nullable=True)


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

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    name = Column(String(255), nullable=False)
    api_key_hash = Column(String(64), nullable=False, unique=True)
    is_active = Column(Boolean, nullable=False, server_default="true")
    created_at = Column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at = Column(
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

    service_principal_id = Column(
        UUID(as_uuid=True),
        ForeignKey("service_principals.id", ondelete="CASCADE"),
        primary_key=True,
    )
    role_id = Column(
        UUID(as_uuid=True),
        ForeignKey("roles.id", ondelete="CASCADE"),
        primary_key=True,
    )
    assigned_at = Column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    assigned_by = Column(UUID(as_uuid=True), nullable=True)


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

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    role_id = Column(
        UUID(as_uuid=True),
        ForeignKey("roles.id", ondelete="RESTRICT"),
        nullable=False,
    )
    user_id = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
    )
    service_principal_id = Column(
        UUID(as_uuid=True),
        ForeignKey("service_principals.id", ondelete="CASCADE"),
        nullable=True,
    )
    is_active = Column(Boolean, nullable=False, server_default="true")
    created_at = Column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at = Column(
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
    """

    __tablename__ = "access_requests"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'approved', 'declined')",
            name="chk_access_requests_status",
        ),
        Index("idx_access_requests_status_created", "status", "created_at"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    email = Column(String(255), nullable=False)
    display_name = Column(String(255), nullable=False)
    organization = Column(String(255), nullable=True)
    reason = Column(Text, nullable=True)
    status = Column(String(20), nullable=False, server_default="pending")
    created_at = Column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    decided_at = Column(TIMESTAMP(timezone=True), nullable=True)
    decided_by_user_id = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    user_id = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )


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
        revoked_reason: ``logout``, ``reuse_detected``, ``password_changed``,
            or ``deactivated``; NULL while live.
        user_agent: The browser that started the session.
        ip_address: The address that started the session, as the proxy reported it.
    """

    __tablename__ = "user_sessions"
    __table_args__ = (Index("idx_user_sessions_user_live", "user_id", "revoked_at"),)

    id = Column(UUID(as_uuid=True), primary_key=True)
    user_id = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    current_token_id = Column(String(32), nullable=False)
    previous_token_id = Column(String(32), nullable=True)
    created_at = Column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    last_rotated_at = Column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    revoked_at = Column(TIMESTAMP(timezone=True), nullable=True)
    revoked_reason = Column(String(40), nullable=True)
    user_agent = Column(String(255), nullable=True)
    ip_address = Column(String(45), nullable=True)


class DelegatedResourceMode(StrEnum):
    """Whether a delegated credential covers a whole workspace or a fixed run list."""

    WORKSPACE = "workspace"
    RUNS = "runs"


class DelegatedScope(StrEnum):
    """Read and draft grants a delegated credential may carry."""

    DATA_READ = "data:read"
    EXPERIMENTS_READ = "experiments:read"
    ARTIFACTS_READ = "artifacts:read"
    ARTIFACTS_DRAFT = "artifacts:draft"
    TEMPLATES_READ = "templates:read"


DELEGATED_ROLE_CEILINGS: frozenset[str] = frozenset({"viewer", "technician", "scientist"})
DELEGATED_FIXED_RUN_MIN = 1
DELEGATED_FIXED_RUN_MAX = 12


class DelegatedCredential(Base):
    """One hash-only delegated credential; the secret exists only in the create response.

    Authority is never carried in the credential. Every request intersects the live
    workspace membership with the columns here, so a promotion cannot raise the
    issue-time ``role_ceiling`` and a revocation applies to work already in flight.

    Attributes:
        id: Primary key UUID, also the public token identifier clients revoke by.
        workspace_id: The single workspace this credential can select.
        user_id: The human whose live membership the credential borrows.
        name: Human-supplied label shown in the settings list.
        secret_hash: SHA-256 hex digest of the presented secret; the lookup key.
        fingerprint: Public non-invertible digest of ``secret_hash`` for display
            and for naming the credential in queued work.
        role_ceiling: Issue-time role the effective role is clamped down to.
        resource_mode: ``workspace`` or the fixed ``runs`` allow-list.
        issued_at: When the secret was minted.
        expires_at: Hard expiry; checked live on every request.
        revoked_at: When the credential was revoked; NULL while live.
        revoked_reason: Why it was revoked; NULL while live.
    """

    __tablename__ = "delegated_credentials"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_delegated_credentials_id_workspace"),
        CheckConstraint(
            vocabulary_check("resource_mode", DelegatedResourceMode),
            name="chk_delegated_credentials_resource_mode",
        ),
        CheckConstraint(
            "role_ceiling IN ('viewer', 'technician', 'scientist')",
            name="chk_delegated_credentials_role_ceiling",
        ),
        CheckConstraint(
            "secret_hash ~ '^[0-9a-f]{64}$'",
            name="chk_delegated_credentials_secret_hash",
        ),
        CheckConstraint(
            "fingerprint = left(encode(sha256(decode(secret_hash, 'escape')), 'hex'), 16)",
            name="chk_delegated_credentials_fingerprint",
        ),
        CheckConstraint(
            "expires_at > issued_at",
            name="chk_delegated_credentials_expiry_after_issue",
        ),
        CheckConstraint(
            "(revoked_at IS NULL) = (revoked_reason IS NULL)",
            name="chk_delegated_credentials_revocation_coherent",
        ),
        Index(
            "idx_delegated_credentials_user_workspace_live",
            "user_id",
            "workspace_id",
            "revoked_at",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    user_id = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    name = Column(String(120), nullable=False)
    secret_hash = Column(String(64), nullable=False, unique=True)
    fingerprint = Column(String(16), nullable=False)
    role_ceiling = Column(String(50), nullable=False)
    resource_mode = Column(String(16), nullable=False)
    issued_at = Column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    expires_at = Column(TIMESTAMP(timezone=True), nullable=False)
    revoked_at = Column(TIMESTAMP(timezone=True), nullable=True)
    revoked_reason = Column(String(40), nullable=True)


class DelegatedCredentialScope(Base):
    """One granted scope of a delegated credential, stored as a row so grants stay auditable.

    Attributes:
        credential_id: The credential carrying the scope.
        scope: Member of ``DelegatedScope``.
    """

    __tablename__ = "delegated_credential_scopes"
    __table_args__ = (
        CheckConstraint(
            vocabulary_check("scope", DelegatedScope),
            name="chk_delegated_credential_scopes_scope",
        ),
    )

    credential_id = Column(
        UUID(as_uuid=True),
        ForeignKey("delegated_credentials.id", ondelete="CASCADE"),
        primary_key=True,
    )
    scope = Column(String(32), primary_key=True)


class DelegatedCredentialRun(Base):
    """One run a fixed-run credential may read; the list never grows with study membership.

    The composite foreign keys make the shared workspace a database fact, so a run
    from another workspace cannot enter an allow-list through an application bug.

    Attributes:
        credential_id: The fixed-run credential.
        run_id: The visible run.
        workspace_id: Workspace both rows must already belong to.
    """

    __tablename__ = "delegated_credential_runs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["credential_id", "workspace_id"],
            ["delegated_credentials.id", "delegated_credentials.workspace_id"],
            name="delegated_credential_runs_credential_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="delegated_credential_runs_run_id_fkey",
            ondelete="CASCADE",
        ),
        Index("idx_delegated_credential_runs_run", "run_id"),
    )

    credential_id = Column(UUID(as_uuid=True), primary_key=True)
    run_id = Column(UUID(as_uuid=True), primary_key=True)
    workspace_id = Column(UUID(as_uuid=True), nullable=False)


class DelegatedCredentialUsage(Base):
    """Bounded last-use record, kept off the credential row that every request share-locks.

    A request holds ``FOR SHARE`` on its credential while it resolves, so a concurrent
    revocation serializes against that read. Writing last-use to the same row would need
    its exclusive lock and would deadlock two concurrent requests, so it lives here and is
    written on its own connection at most once per ``DELEGATED_LAST_USE_INTERVAL``.

    Attributes:
        credential_id: The credential that was presented.
        last_used_at: Start of the most recent interval in which it was presented.
    """

    __tablename__ = "delegated_credential_usage"

    credential_id = Column(
        UUID(as_uuid=True),
        ForeignKey("delegated_credentials.id", ondelete="CASCADE"),
        primary_key=True,
    )
    last_used_at = Column(TIMESTAMP(timezone=True), nullable=False)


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

    parent_metric_id = Column(
        UUID(as_uuid=True),
        ForeignKey("measurement_types.id", ondelete="CASCADE"),
        primary_key=True,
    )
    child_metric_id = Column(
        UUID(as_uuid=True),
        ForeignKey("measurement_types.id", ondelete="CASCADE"),
        primary_key=True,
    )
    priority = Column(Integer, nullable=False, default=0, server_default="0")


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

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    filename = Column(String(255), nullable=False)
    file_path = Column(Text, nullable=True)
    file_size = Column(Integer, nullable=False)
    status = Column(String(20), nullable=False, server_default="completed")
    upload_metadata = Column(JSONB, nullable=True)
    created_at = Column(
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
            postgresql_where=text("ts_utc IS NOT NULL"),
        ),
        Index("idx_measurements_metadata_gin", "metadata", postgresql_using="gin"),
        Index("idx_measurements_run_time", "run_id", text("time_hours DESC")),
        Index("idx_measurements_ts_utc", "ts_utc"),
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

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    file_id = Column(UUID(as_uuid=True), nullable=True)
    run_id = Column(UUID(as_uuid=True), nullable=True)
    acquisition_id = Column(UUID(as_uuid=True), nullable=True)
    acquisition_source_segment_id = Column(UUID(as_uuid=True), nullable=True)
    observation_origin = Column(JSONB, nullable=True)
    measurement_type_id = Column(
        UUID(as_uuid=True), ForeignKey("measurement_types.id"), nullable=False
    )
    measurement_type_version = Column(Integer, nullable=True)
    time_hours = Column(Float, nullable=False)
    ts_utc = Column(TIMESTAMP(timezone=True), nullable=True)
    ts_raw = Column(String(100), nullable=True)
    time_source = Column(String(20), nullable=True, server_default="export")
    timezone = Column(String(64), nullable=True)
    unit_id = Column(UUID(as_uuid=True), ForeignKey("units.id"), nullable=True)
    quality = Column(String(20), nullable=False, server_default="good")
    measurement_metadata = Column("metadata", JSONB, nullable=True)
    value_numeric = Column(Float, nullable=True)
    value_text = Column(Text, nullable=True)
    value_json = Column(JSONB, nullable=True)
    binary_data = Column(LargeBinary, nullable=True)
    normalized_measurement_id = Column(
        UUID(as_uuid=True),
        ForeignKey("measurements_normalized.id", ondelete="SET NULL"),
        nullable=True,
    )
    ingestion_job_id = Column(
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

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    action_type = Column(String(50), nullable=False)
    status = Column(String(20), nullable=False, server_default="applied")
    actor = Column(String(255), nullable=False)
    reason = Column(Text, nullable=True)
    note = Column(Text, nullable=True)
    affected_measurement_ids = Column(JSONB, nullable=True)
    target_identity = Column(JSONB, nullable=True)
    selection_query = Column(JSONB, nullable=True)
    before_state = Column(JSONB, nullable=True)
    after_state = Column(JSONB, nullable=True)
    audit_target_metadata = Column(JSONB, nullable=True)
    reversed_action_id = Column(
        UUID(as_uuid=True),
        nullable=True,
    )
    reversed_by_action_id = Column(
        UUID(as_uuid=True),
        nullable=True,
    )
    created_at = Column(
        "created_at",
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at = Column(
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

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    run_id = Column(
        UUID(as_uuid=True),
        ForeignKey("runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    measurement_type_id = Column(
        UUID(as_uuid=True),
        ForeignKey("measurement_types.id", ondelete="CASCADE"),
        nullable=False,
    )
    value_numeric = Column(Float, nullable=True)
    value_text = Column(Text, nullable=True)
    value_json = Column(JSONB, nullable=True)
    run_metadata = Column("metadata", JSONB, nullable=True)
    created_at = Column(
        "created_at",
        TIMESTAMP(timezone=True),
        nullable=True,
        server_default=text("CURRENT_TIMESTAMP"),
    )


class AnalysisRun(Base):
    """Persisted execution record for reproducible analysis results.

    Attributes:
        id: Primary key UUID.
        workspace_id: Required direct workspace owner.
        uploaded_file_id: Optional uploaded file analyzed by the run.
        run_id: Optional run linked through analyzed measurements.
        input_manifest_id: Immutable retained input manifest for scientific scalar executions.
        analysis_type: Analysis family executed.
        method_version: Versioned calculation method identifier.
        parameters: JSONB request parameters.
        input_query: JSONB description of the selected input data.
        input_measurement_ids: JSONB list of measurement ids used as inputs.
        quality_filter: JSONB quality values included in the run.
        selected_variables: JSONB variable selections by role.
        warnings: JSONB non-fatal analysis warnings.
        status: Execution status.
        created_at: Timestamp of analysis execution.
        created_by: Actor who created the analysis run.
    """

    __tablename__ = "analysis_runs"
    __table_args__ = (
        UniqueConstraint("input_manifest_id", name="uq_analysis_run_input_manifest"),
        UniqueConstraint("id", "input_manifest_id", name="uq_analysis_runs_id_manifest"),
        UniqueConstraint("id", "run_id", "workspace_id", name="uq_analysis_runs_id_run_workspace"),
        ForeignKeyConstraint(
            ["input_manifest_id", "workspace_id"],
            ["scientific_input_manifests.id", "scientific_input_manifests.workspace_id"],
            name="analysis_run_input_manifest_fkey", ondelete="RESTRICT",
        ),
        CheckConstraint(
            "(analysis_type = 'scientific_scalar') = (input_manifest_id IS NOT NULL) "
            "AND (input_manifest_id IS NULL OR (status = 'completed' "
            "AND input_measurement_ids IS NULL AND run_id IS NOT NULL))",
            name="chk_analysis_run_scientific_manifest",
        ),
        Index("idx_analysis_runs_uploaded_file_id", "uploaded_file_id"),
        Index("idx_analysis_runs_run_id", "run_id"),
        Index("idx_analysis_runs_created_at", "created_at"),
        UniqueConstraint("id", "workspace_id", name="uq_analysis_runs_id_workspace"),
        Index("idx_analysis_runs_workspace_created", "workspace_id", "created_at"),
        ForeignKeyConstraint(
            ["uploaded_file_id", "workspace_id"],
            ["uploaded_files.id", "uploaded_files.workspace_id"],
            name="analysis_runs_uploaded_file_id_fkey",
            ondelete="SET NULL",
            info={"postgresql_set_null_columns": ("uploaded_file_id",)},
        ),
        ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="analysis_runs_run_id_fkey",
            ondelete="SET NULL",
            info={"postgresql_set_null_columns": ("run_id",)},
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    uploaded_file_id = Column(
        UUID(as_uuid=True),
        nullable=True,
    )
    run_id = Column(UUID(as_uuid=True), nullable=True)
    input_manifest_id = Column(UUID(as_uuid=True), nullable=True)
    analysis_type = Column(String(50), nullable=False)
    method_version = Column(String(100), nullable=False)
    parameters = Column(JSONB, nullable=True)
    input_query = Column(JSONB, nullable=True)
    input_measurement_ids = Column(JSONB, nullable=True)
    quality_filter = Column(JSONB, nullable=True)
    selected_variables = Column(JSONB, nullable=True)
    warnings = Column(JSONB, nullable=True)
    status = Column(String(20), nullable=False, server_default="completed")
    created_at = Column(
        "created_at",
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    created_by = Column(String(255), nullable=True)

    results = relationship(
        "AnalysisResult",
        back_populates="analysis_run",
        cascade="all, delete-orphan",
    )


class AnalysisResult(Base):
    """Persisted output from one analysis calculation.

    Attributes:
        id: Primary key UUID.
        analysis_run_id: Parent analysis execution.
        result_type: Result family (`growth_rate`, `yield`, `peaks`).
        measurement_type_id: Optional metric identity associated with the output.
        variable_code: Selected variable code.
        variable_display_name: Selected variable display name.
        scalar_outputs: JSONB scalar result values.
        series_outputs: JSONB time-series or peak result values.
        window_outputs: JSONB selected analysis windows.
        warnings: JSONB result-specific warnings.
        created_at: Timestamp of result creation.
    """

    __tablename__ = "analysis_results"
    __table_args__ = (
        UniqueConstraint("id", "analysis_run_id", name="uq_analysis_results_id_run"),
        Index("idx_analysis_results_run_id", "analysis_run_id"),
        Index("idx_analysis_results_type", "result_type"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    analysis_run_id = Column(
        UUID(as_uuid=True), ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False
    )
    result_type = Column(String(50), nullable=False)
    measurement_type_id = Column(
        UUID(as_uuid=True), ForeignKey("measurement_types.id", ondelete="SET NULL"), nullable=True
    )
    variable_code = Column(String(100), nullable=True)
    variable_display_name = Column(String(255), nullable=True)
    scalar_outputs = Column(JSONB, nullable=True)
    series_outputs = Column(JSONB, nullable=True)
    window_outputs = Column(JSONB, nullable=True)
    warnings = Column(JSONB, nullable=True)
    created_at = Column(
        "created_at",
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )

    analysis_run = relationship("AnalysisRun", back_populates="results")


class DerivedMetric(Base):
    """Versioned scalar or structured metric materialized from analysis results.

    Attributes:
        id: Primary key UUID.
        run_id: Parent run the derived value summarizes.
        analysis_run_id: Analysis execution that produced the value.
        analysis_result_id: Analysis result row that produced the value.
        result_type: Analysis output type such as ``growth_rate`` or ``yield``.
        measurement_type_id: Optional source metric identity associated with the output.
        variable_code: Selected source variable code.
        method_version: Versioned calculation method identifier.
        version: Monotonic append-only version for this run/result/method key.
        lineage_hash: Hash of curated Measurement inputs used for freshness checks.
        value_numeric: Primary numeric value when the output has one.
        value_json: Full structured output payload.
        quality_filter: Quality values included during recomputation. ``NULL`` on
            legacy rows predating this capture; such rows are hidden from filtered
            latest reads (issue #350) until the run is recomputed.
        input_measurement_ids: Curated Measurement ids used by the analysis.
        stale: Stored freshness flag at write/read time.
        created_by: Actor that triggered materialization.
        created_at: Timestamp of materialization.
    """

    __tablename__ = "derived_metrics"
    __table_args__ = (
        UniqueConstraint(
            "run_id",
            "result_type",
            "variable_code",
            "method_version",
            "version",
            name="uq_derived_metrics_version",
        ),
        Index("idx_derived_metrics_run_created", "run_id", "created_at"),
        Index(
            "idx_derived_metrics_latest_key",
            "run_id",
            "result_type",
            "variable_code",
            "method_version",
            "version",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    run_id = Column(UUID(as_uuid=True), ForeignKey("runs.id", ondelete="CASCADE"), nullable=False)
    analysis_run_id = Column(
        UUID(as_uuid=True), ForeignKey("analysis_runs.id", ondelete="SET NULL"), nullable=True
    )
    analysis_result_id = Column(
        UUID(as_uuid=True), ForeignKey("analysis_results.id", ondelete="SET NULL"), nullable=True
    )
    result_type = Column(String(50), nullable=False)
    measurement_type_id = Column(
        UUID(as_uuid=True), ForeignKey("measurement_types.id", ondelete="SET NULL"), nullable=True
    )
    variable_code = Column(String(100), nullable=True)
    variable_display_name = Column(String(255), nullable=True)
    method_version = Column(String(100), nullable=False)
    version = Column(Integer, nullable=False)
    lineage_hash = Column(String(64), nullable=False)
    value_numeric = Column(Float, nullable=True)
    value_json = Column(JSONB, nullable=True)
    quality_filter = Column(JSONB, nullable=True)
    input_measurement_ids = Column(JSONB, nullable=True)
    stale = Column(Boolean, nullable=False, server_default="false")
    created_by = Column(String(255), nullable=True)
    created_at = Column(
        "created_at",
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )


class AuditLog(Base):
    """Append-only audit log; a database trigger, never application code, writes the hash columns.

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
        hash_version: Hash algorithm version; the chain trigger always writes 2.
        row_hash: SHA-256 hash of the row payload, computed in Postgres.
        prev_hash: Previous row's row_hash carried forward to link the chain.
    """

    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("idx_audit_logs_idempotency_key", "idempotency_key"),
    )

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    event_time = Column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    actor = Column(String(255), nullable=False)
    action = Column(String(50), nullable=False)
    target_type = Column(String(50), nullable=False)
    target_id = Column(String(64), nullable=True)
    before_json = Column(JSONB, nullable=True)
    after_json = Column(JSONB, nullable=True)
    request_id = Column(String(64), nullable=True)
    ip_address = Column(String(45), nullable=True)
    user_agent = Column(String(255), nullable=True)
    workspace_id = Column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=True,
    )
    idempotency_key = Column(String(160), nullable=True)
    hash_version = Column(
        SmallInteger,
        nullable=False,
        server_default=text("2"),
    )
    row_hash = Column(String(64), nullable=False)
    prev_hash = Column(String(64), nullable=True)


class AuditIdempotencyKey(Base):
    """Global reservation for one replayable audit event.

    PostgreSQL cannot enforce a key-only unique index across the ``audit_logs``
    partitions, so this non-partitioned table holds the key instead.

    Attributes:
        idempotency_key: Deterministic logical event identity.
        created_at: Database timestamp at which the key was first reserved.
    """

    __tablename__ = "audit_idempotency_keys"

    idempotency_key = Column(String(160), primary_key=True)
    created_at = Column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )


class ExperimentStatus(StrEnum):
    """Lifecycle state of a study; ``legacy`` preserves a pre-planning value verbatim."""

    PLANNED = "planned"
    ACTIVE = "active"
    COMPLETED = "completed"
    ARCHIVED = "archived"
    LEGACY = "legacy"


class ExperimentType(StrEnum):
    """Study classification; ``unknown`` is what backfilled records carry and cannot be authored."""

    PROCESS_DEVELOPMENT = "process_development"
    OPTIMIZATION = "optimization"
    CHARACTERIZATION = "characterization"
    COMPARISON = "comparison"
    OTHER = "other"
    UNKNOWN = "unknown"


class Experiment(Base):
    """Planned or historical study grouping runs, with authored-revision counters.

    ``record_revision`` advances once per non-no-op authored edit and is the ETag;
    ``context_revision`` advances only when scientific study context changes (units,
    bindings, roles, assignments). Neither touches ``Run.data_revision``.

    Attributes:
        id: Primary key UUID, auto-generated.
        workspace_id: Required direct workspace owner.
        name: Experiment name.
        description: Detailed description.
        objective: Scientific/engineering objective.
        status: Lifecycle state from ``ExperimentStatus``.
        legacy_status: Original stored status when ``status`` is ``legacy``, else null.
        experiment_type: Study classification from ``ExperimentType``.
        program: Program facet used for discovery.
        owner_membership_id: Optional same-workspace human membership; grants nothing.
        predecessor_id: Optional same-workspace experiment this study follows.
        record_revision: Authored-edit counter; 0 for records that predate planning.
        context_revision: Scientific-context counter; 0 for records that predate planning.
        started_at: First authored start or first binding time, never inferred for legacy rows.
        completed_at: Most recent authored completion time, retained after reopening.
        archived_at: Most recent authored archive time, retained after restoring.
        archived_from_status: Exact prior state of a new archive, null when unknown or restored.
        experiment_metadata: JSONB for flexible metadata.
        created_at: Timestamp of creation.
        updated_at: Timestamp of last modification.
    """

    __tablename__ = "experiments"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_experiments_id_workspace"),
        Index("idx_experiments_workspace_name", "workspace_id", "name"),
        Index(
            "idx_experiments_workspace_created_id",
            "workspace_id",
            text("created_at DESC"),
            text("id DESC"),
        ),
        Index(
            "idx_experiments_workspace_status_created",
            "workspace_id",
            "status",
            text("created_at DESC"),
            text("id DESC"),
        ),
        CheckConstraint(
            vocabulary_check("status", ExperimentStatus), name="chk_experiments_status"
        ),
        CheckConstraint(
            "(status = 'legacy') = (legacy_status IS NOT NULL)",
            name="chk_experiments_legacy_status",
        ),
        CheckConstraint(
            vocabulary_check("experiment_type", ExperimentType),
            name="chk_experiments_experiment_type",
        ),
        CheckConstraint("record_revision >= 0", name="chk_experiments_record_revision_nonnegative"),
        CheckConstraint(
            "context_revision >= 0", name="chk_experiments_context_revision_nonnegative"
        ),
        CheckConstraint(
            "archived_from_status IS NULL OR (status = 'archived' "
            "AND archived_from_status IN ('planned','active','completed'))",
            name="chk_experiments_archived_from_status",
        ),
        CheckConstraint(
            "predecessor_id IS NULL OR predecessor_id <> id",
            name="chk_experiments_predecessor_not_self",
        ),
        ForeignKeyConstraint(
            ["owner_membership_id", "workspace_id"],
            ["workspace_memberships.id", "workspace_memberships.workspace_id"],
            name="experiments_owner_membership_id_fkey",
            ondelete="SET NULL",
            info={"postgresql_set_null_columns": ("owner_membership_id",)},
        ),
        ForeignKeyConstraint(
            ["predecessor_id", "workspace_id"],
            ["experiments.id", "experiments.workspace_id"],
            name="experiments_predecessor_id_fkey",
            ondelete="SET NULL",
            info={"postgresql_set_null_columns": ("predecessor_id",)},
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    objective = Column(Text, nullable=True)
    status = Column(String(20), nullable=False, server_default="active")
    legacy_status = Column(String(20), nullable=True)
    experiment_type = Column(String(30), nullable=False, server_default="unknown")
    program = Column(String(120), nullable=True)
    owner_membership_id = Column(UUID(as_uuid=True), nullable=True)
    predecessor_id = Column(UUID(as_uuid=True), nullable=True)
    record_revision = Column(BigInteger, nullable=False, server_default=text("0"))
    context_revision = Column(BigInteger, nullable=False, server_default=text("0"))
    started_at = Column(TIMESTAMP(timezone=True), nullable=True)
    completed_at = Column(TIMESTAMP(timezone=True), nullable=True)
    archived_at = Column(TIMESTAMP(timezone=True), nullable=True)
    archived_from_status = Column(String(20), nullable=True)
    experiment_metadata = Column("metadata", JSONB, nullable=True)
    created_at = Column(
        "created_at",
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at = Column(
        "updated_at",
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
        onupdate=text("CURRENT_TIMESTAMP"),
    )


class RunOriginKind(StrEnum):
    """How the absolute origin of a run was established."""

    DECLARED = "declared"
    DERIVED = "derived"


class RunExecutionKind(StrEnum):
    """Physical container of one process execution, declared by the authoring path.

    Only an actual process execution carries a kind. An assay well is a measurement
    location, never a run, so no member describes one. ``UNKNOWN`` is what a run
    authored before the declaration existed holds; it is never inferred from scale,
    vessel volume or run name.
    """

    VESSEL = "vessel"
    CULTURE_WELL = "culture_well"
    UNKNOWN = "unknown"


class Run(Base):
    """One fermentation or bioprocess run, optionally grouped under an Experiment.

    Attributes:
        id: Primary key UUID, auto-generated.
        workspace_id: Required direct workspace owner.
        experiment_id: Optional reference to parent experiment.
        name: Run name/identifier.
        description: Run description.
        status: Run status (draft, running, completed, archived).
        execution_kind: ``RunExecutionKind`` declaration of the physical container.
        timezone: IANA timezone for this run's data.
        origin_ts_utc: Absolute UTC instant from which elapsed hours are measured.
        origin_kind: Whether the origin was declared or derived from source timestamps.
        run_start_ts_utc: Run start timestamp in UTC.
        run_end_ts_utc: Run end timestamp in UTC.
        run_metadata: JSONB for flexible metadata.
        data_revision: Monotonic freshness identity for persisted scientific plot inputs.
        created_at: Timestamp of creation.
        updated_at: Timestamp of last modification.
    """

    __tablename__ = "runs"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_runs_id_workspace"),
        CheckConstraint(
            "data_revision >= 0",
            name="chk_runs_data_revision_nonnegative",
        ),
        CheckConstraint(
            vocabulary_check("execution_kind", RunExecutionKind),
            name="chk_runs_execution_kind",
        ),
        CheckConstraint(
            "(origin_ts_utc IS NULL AND origin_kind IS NULL) OR "
            "(origin_ts_utc IS NOT NULL AND origin_kind IN ('declared', 'derived'))",
            name="chk_runs_origin_coherent",
        ),
        Index(
            "idx_runs_workspace_created_id",
            "workspace_id",
            text("created_at DESC"),
            text("id DESC"),
        ),
        Index(
            "idx_runs_workspace_status_created",
            "workspace_id",
            "status",
            text("created_at DESC"),
            text("id DESC"),
        ),
        Index(
            "idx_runs_workspace_seed",
            "workspace_id",
            text(
                "(CASE WHEN jsonb_typeof(metadata -> 'seed') = 'number' "
                "AND (metadata ->> 'seed') ~ '^-?[0-9]+$' "
                "AND (metadata ->> 'seed')::numeric >= -9223372036854775808 "
                "AND (metadata ->> 'seed')::numeric <= 9223372036854775807 "
                "THEN (metadata ->> 'seed')::bigint ELSE NULL END)"
            ),
        ),
        Index(
            "idx_runs_metadata_tags_gin",
            text("(metadata -> 'tags') jsonb_path_ops"),
            postgresql_using="gin",
        ),
        Index(
            "uq_runs_workspace_corpus_run_key",
            "workspace_id",
            text("(metadata ->> 'corpus_run_key')"),
            unique=True,
            postgresql_where=text(
                "metadata ? 'corpus_run_key' AND length(metadata ->> 'corpus_run_key') > 0"
            ),
        ),
        Index("idx_runs_workspace_name", "workspace_id", "name"),
        Index("idx_runs_experiment_id", "experiment_id"),
        Index("idx_runs_status", "status"),
        ForeignKeyConstraint(
            ["experiment_id", "workspace_id"],
            ["experiments.id", "experiments.workspace_id"],
            name="runs_experiment_id_fkey",
            ondelete="SET NULL",
            info={"postgresql_set_null_columns": ("experiment_id",)},
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    experiment_id = Column(
        UUID(as_uuid=True),
        nullable=True,
    )
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    status = Column(String(20), nullable=False, server_default="draft")
    execution_kind = Column(
        String(20), nullable=False, server_default=RunExecutionKind.UNKNOWN.value
    )
    timezone = Column(String(64), nullable=True)
    origin_ts_utc = Column(TIMESTAMP(timezone=True), nullable=True)
    origin_kind = Column(String(20), nullable=True)
    run_start_ts_utc = Column(TIMESTAMP(timezone=True), nullable=True)
    run_end_ts_utc = Column(TIMESTAMP(timezone=True), nullable=True)
    run_metadata = Column("metadata", JSONB, nullable=True)
    data_revision = Column(BigInteger, nullable=False, server_default=text("0"))
    created_at = Column(
        "created_at",
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at = Column(
        "updated_at",
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
        onupdate=text("CURRENT_TIMESTAMP"),
    )


class SampleRole(StrEnum):
    """Declared role of a planned unit's sample in the study."""

    TREATMENT = "treatment"
    CONTROL = "control"
    BLANK = "blank"
    UNCLASSIFIED = "unclassified"


class DesignRole(StrEnum):
    """Declared design-point classification of a planned unit."""

    FACTORIAL = "factorial"
    CENTER_POINT = "center_point"
    VALIDATION = "validation"
    UNSPECIFIED = "unspecified"


class ReplicateKind(StrEnum):
    """Declared replicate kind of a planned unit; a declaration, not proof of independence."""

    BIOLOGICAL = "biological"
    TECHNICAL = "technical"
    UNSPECIFIED = "unspecified"


class FactorKind(StrEnum):
    """Value type of a factor: a finite numeric quantity or an approved categorical level."""

    NUMERIC = "numeric"
    CATEGORICAL = "categorical"


class ConditionKind(StrEnum):
    """Whether an assignment states what was planned or what was recorded."""

    PLANNED = "planned"
    RECORDED = "recorded"


class CommandReceipt(Base):
    """Reference-only receipt of one committed scoped command, kept as long as its result.

    Identity is workspace, principal, operation and client key. ``request_hash`` covers the
    validated body, path parameters and precondition so a reused key with different content
    is a conflict. Only successful commands leave a row; the row commits with the domain,
    history and audit writes it references and is never updated.

    Attributes:
        id: Primary key UUID.
        workspace_id: Workspace the command ran in.
        principal_id: Authenticated principal that issued the command.
        principal_type: ``user`` or ``service``.
        operation: Stable operation name such as ``experiment.create``.
        idempotency_key: Client-supplied key, unique within the scope above.
        request_hash: SHA-256 of the canonical request.
        status_code: HTTP status the original response carried.
        result_kind: Kind of the referenced result, including a multi-experiment move.
        result_id: Identifier of the result.
        result_record_revision: Result record revision at commit.
        result_context_revision: Result context revision at commit.
        experiment_id: Same-workspace experiment result, so the receipt lives as long as it.
        result_experiment_ids: Immutable original parent IDs of a multi-experiment result.
        committed_at: Database commit time of the original command.
    """

    __tablename__ = "command_receipts"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "principal_id",
            "operation",
            "idempotency_key",
            name="uq_command_receipts_scope_key",
        ),
        UniqueConstraint(
            "id", "experiment_id", "workspace_id",
            name="uq_command_receipts_id_experiment_workspace",
        ),
        UniqueConstraint("id", "workspace_id", name="uq_command_receipts_id_workspace"),
        CheckConstraint(
            "principal_type IN ('user', 'service')", name="chk_command_receipts_principal_type"
        ),
        CheckConstraint(
            "status_code BETWEEN 200 AND 299", name="chk_command_receipts_status_code"
        ),
        CheckConstraint(
            "result_kind <> 'experiment' "
            "OR (experiment_id IS NOT NULL AND result_id = experiment_id)",
            name="chk_command_receipts_experiment_result",
        ),
        CheckConstraint(
            "result_kind <> 'experiment_move' OR (result_id = id AND experiment_id IS NULL "
            "AND result_record_revision IS NULL AND result_context_revision IS NULL "
            "AND result_experiment_ids IS NOT NULL "
            "AND cardinality(result_experiment_ids) BETWEEN 1 AND 1000)",
            name="chk_command_receipts_move_result",
        ),
        ForeignKeyConstraint(
            ["experiment_id", "workspace_id"],
            ["experiments.id", "experiments.workspace_id"],
            name="command_receipts_experiment_id_fkey",
            ondelete="CASCADE",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    principal_id = Column(UUID(as_uuid=True), nullable=False)
    principal_type = Column(String(10), nullable=False)
    operation = Column(String(60), nullable=False)
    idempotency_key = Column(String(128), nullable=False)
    request_hash = Column(String(64), nullable=False)
    status_code = Column(SmallInteger, nullable=False)
    result_kind = Column(String(30), nullable=False)
    result_id = Column(UUID(as_uuid=True), nullable=True)
    result_record_revision = Column(BigInteger, nullable=True)
    result_context_revision = Column(BigInteger, nullable=True)
    experiment_id = Column(UUID(as_uuid=True), nullable=True)
    result_experiment_ids = Column(ARRAY(UUID(as_uuid=True)), nullable=True)
    committed_at = Column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )


class CommandReceiptExperiment(Base):
    """Immutable result revisions retained independently with each command parent.

    Attributes:
        receipt_id: Shared command receipt whose result includes this parent.
        experiment_id: Same-workspace parent whose deletion removes this association.
        workspace_id: Workspace shared by the receipt and experiment.
        record_revision: Parent record revision at the original command commit.
        context_revision: Parent scientific context revision at the original command commit.
    """

    __tablename__ = "command_receipt_experiments"
    __table_args__ = (
        CheckConstraint("record_revision >= 0", name="chk_receipt_experiments_record_revision"),
        CheckConstraint("context_revision >= 0", name="chk_receipt_experiments_context_revision"),
        ForeignKeyConstraint(
            ["experiment_id", "workspace_id"],
            ["experiments.id", "experiments.workspace_id"],
            name="command_receipt_experiments_experiment_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["receipt_id", "workspace_id"],
            ["command_receipts.id", "command_receipts.workspace_id"],
            name="command_receipt_experiments_receipt_id_fkey",
            deferrable=True,
            initially="DEFERRED",
        ),
        Index("idx_receipt_experiments_parent", "experiment_id", "workspace_id"),
    )

    receipt_id = Column(UUID(as_uuid=True), primary_key=True)
    experiment_id = Column(UUID(as_uuid=True), primary_key=True)
    workspace_id = Column(UUID(as_uuid=True), primary_key=True)
    record_revision = Column(BigInteger, nullable=False)
    context_revision = Column(BigInteger, nullable=False)


class ExperimentReferenceRun(Base):
    """Labeled historical comparison evidence that never changes a run's home.

    Attributes:
        id: Stable UUID for this add/remove interval.
        workspace_id: Workspace shared by the experiment and run.
        experiment_id: Study displaying the reference.
        run_id: Referenced run, disjoint from this study's current home runs.
        label: Explicit reference label frozen when added.
        position: Explicit display order frozen when added.
        added_at: Authored addition time.
        added_change_id: Immutable addition evidence.
        removed_at: Authored removal time, null while active.
        removed_change_id: Immutable removal evidence, null while active.
    """

    __tablename__ = "experiment_reference_runs"
    __table_args__ = (
        CheckConstraint("char_length(btrim(label)) > 0", name="chk_reference_runs_label"),
        CheckConstraint("position > 0", name="chk_reference_runs_position"),
        CheckConstraint(
            "(removed_at IS NULL) = (removed_change_id IS NULL)",
            name="chk_reference_runs_removed_pair",
        ),
        ForeignKeyConstraint(
            ["experiment_id", "workspace_id"],
            ["experiments.id", "experiments.workspace_id"],
            name="experiment_reference_runs_experiment_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="experiment_reference_runs_run_id_fkey",
            ondelete="NO ACTION",
        ),
        ForeignKeyConstraint(
            ["added_change_id", "experiment_id", "workspace_id"],
            [
                "experiment_changes.id",
                "experiment_changes.experiment_id",
                "experiment_changes.workspace_id",
            ],
            name="experiment_reference_runs_added_change_id_fkey",
            deferrable=True,
            initially="DEFERRED",
        ),
        ForeignKeyConstraint(
            ["removed_change_id", "experiment_id", "workspace_id"],
            [
                "experiment_changes.id",
                "experiment_changes.experiment_id",
                "experiment_changes.workspace_id",
            ],
            name="experiment_reference_runs_removed_change_id_fkey",
            deferrable=True,
            initially="DEFERRED",
        ),
        Index(
            "uq_reference_runs_current",
            "experiment_id",
            "run_id",
            unique=True,
            postgresql_where=text("removed_at IS NULL"),
        ),
        Index("idx_reference_runs_parent_order", "experiment_id", "position", "id"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    experiment_id = Column(UUID(as_uuid=True), nullable=False)
    run_id = Column(UUID(as_uuid=True), nullable=False)
    label = Column(String(120), nullable=False)
    position = Column(Integer, nullable=False)
    added_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    added_change_id = Column(UUID(as_uuid=True), nullable=False)
    removed_at = Column(TIMESTAMP(timezone=True), nullable=True)
    removed_change_id = Column(UUID(as_uuid=True), nullable=True)


class ExperimentCompletionSnapshot(Base):
    """Immutable conclusion and exact scientific context of an authored completion.

    Attributes:
        id: Stable milestone identity.
        workspace_id: Required owner inherited from the experiment.
        experiment_id: Study whose completion was authored.
        record_revision: Resulting lifecycle record revision.
        context_revision: Scientific context revision frozen at completion.
        conclusion: Explicit authored conclusion.
        change_id: Immutable lifecycle change evidence.
        receipt_id: Command committed with the transition and snapshot.
        actor_name: Author display name frozen at completion.
        actor_principal_id: Author principal identity.
        reason: Acknowledgment reason when results are incomplete or unavailable.
        context_snapshot: Complete bounded authored context and native unit definitions.
        response_manifest: Exact prepared result pins or explicit unavailable states.
        digest: SHA-256 of the retained conclusion, context and response manifest.
        publishing_transaction_id: Server-owned transaction that admits its scalar pins.
        created_at: Database milestone creation time.
    """

    __tablename__ = "experiment_completion_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "id", "experiment_id", "workspace_id", name="uq_completion_snapshot_parent"
        ),
        UniqueConstraint(
            "experiment_id", "record_revision", name="uq_completion_snapshots_revision"
        ),
        CheckConstraint(
            "record_revision > 0 AND context_revision >= 0",
            name="chk_completion_snapshots_revisions",
        ),
        CheckConstraint(
            "char_length(btrim(conclusion)) BETWEEN 1 AND 20000",
            name="chk_completion_snapshots_conclusion",
        ),
        CheckConstraint(
            "reason IS NULL OR char_length(btrim(reason)) BETWEEN 1 AND 2000",
            name="chk_completion_snapshots_reason",
        ),
        CheckConstraint(
            "octet_length(context_snapshot::text) <= 8388608",
            name="chk_completion_snapshots_context_size",
        ),
        CheckConstraint(
            "octet_length(response_manifest::text) <= 16777216",
            name="chk_completion_snapshots_manifest_size",
        ),
        CheckConstraint("digest ~ '^[0-9a-f]{64}$'", name="chk_completion_snapshots_digest"),
        ForeignKeyConstraint(
            ["experiment_id", "workspace_id"],
            ["experiments.id", "experiments.workspace_id"],
            name="experiment_completion_snapshots_experiment_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["change_id", "experiment_id", "workspace_id"],
            [
                "experiment_changes.id",
                "experiment_changes.experiment_id",
                "experiment_changes.workspace_id",
            ],
            name="experiment_completion_snapshots_change_id_fkey",
            deferrable=True,
            initially="DEFERRED",
        ),
        ForeignKeyConstraint(
            ["receipt_id", "experiment_id", "workspace_id"],
            [
                "command_receipt_experiments.receipt_id",
                "command_receipt_experiments.experiment_id",
                "command_receipt_experiments.workspace_id",
            ],
            name="experiment_completion_snapshots_receipt_id_fkey",
            deferrable=True,
            initially="DEFERRED",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    experiment_id = Column(UUID(as_uuid=True), nullable=False)
    record_revision = Column(BigInteger, nullable=False)
    context_revision = Column(BigInteger, nullable=False)
    conclusion = Column(Text, nullable=False)
    change_id = Column(UUID(as_uuid=True), nullable=False)
    receipt_id = Column(UUID(as_uuid=True), nullable=False)
    actor_name = Column(String(255), nullable=False)
    actor_principal_id = Column(UUID(as_uuid=True), nullable=False)
    reason = Column(Text, nullable=True)
    publishing_transaction_id = Column(BigInteger, nullable=True)
    context_snapshot = Column(JSONB, nullable=False)
    response_manifest = Column(JSONB, nullable=False)
    digest = Column(String(64), nullable=False)
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class ExperimentCompletionScalarPin(Base):
    """Immutable retained scalar lineage selected by an authored completion milestone.

    Attributes:
        snapshot_id: Completion milestone containing the exact response cell.
        workspace_id: Required owner shared by the milestone and scientific evidence.
        experiment_id: Study owning the milestone and response version.
        response_id: Stable response identity frozen in the milestone.
        run_id: Home or explicitly referenced run frozen in the milestone.
        spec_version_id: Immutable response specification consumed by the execution.
        analysis_run_id: Immutable scientific execution selected at completion.
        analysis_result_id: Exact scalar result of the selected execution.
        input_manifest_id: Immutable retained input graph belonging to the execution.
    """

    __tablename__ = "experiment_completion_scalar_pins"
    __table_args__ = (
        ForeignKeyConstraint(
            ["snapshot_id", "experiment_id", "workspace_id"],
            ["experiment_completion_snapshots.id", "experiment_completion_snapshots.experiment_id",
             "experiment_completion_snapshots.workspace_id"],
            name="completion_scalar_pin_snapshot_fkey", ondelete="CASCADE",
            deferrable=True, initially="DEFERRED",
        ),
        ForeignKeyConstraint(
            ["spec_version_id", "response_id", "experiment_id", "workspace_id"],
            ["experiment_response_spec_versions.id",
             "experiment_response_spec_versions.response_id",
             "experiment_response_spec_versions.experiment_id",
             "experiment_response_spec_versions.workspace_id"],
            name="completion_scalar_pin_spec_fkey", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["analysis_run_id", "run_id", "workspace_id"],
            ["analysis_runs.id", "analysis_runs.run_id", "analysis_runs.workspace_id"],
            name="completion_scalar_pin_execution_fkey", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["analysis_result_id", "analysis_run_id"],
            ["analysis_results.id", "analysis_results.analysis_run_id"],
            name="completion_scalar_pin_result_fkey", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["analysis_run_id", "input_manifest_id"],
            ["analysis_runs.id", "analysis_runs.input_manifest_id"],
            name="completion_scalar_pin_manifest_fkey", ondelete="RESTRICT",
        ),
    )
    snapshot_id = Column(UUID(as_uuid=True), primary_key=True)
    run_id = Column(UUID(as_uuid=True), primary_key=True)
    response_id = Column(UUID(as_uuid=True), primary_key=True)
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    experiment_id = Column(UUID(as_uuid=True), nullable=False)
    spec_version_id = Column(UUID(as_uuid=True), nullable=False)
    analysis_run_id = Column(UUID(as_uuid=True), nullable=False)
    analysis_result_id = Column(UUID(as_uuid=True), nullable=False)
    input_manifest_id = Column(UUID(as_uuid=True), nullable=False)


class ExperimentChange(Base):
    """Immutable authored change to one experiment, with bounded before/after snapshots.

    One row per non-no-op command; ``record_revision`` is the experiment's revision after
    the change and orders the history. A database trigger refuses updates.

    Attributes:
        id: Primary key UUID.
        workspace_id: Workspace of the experiment.
        experiment_id: Experiment the change belongs to.
        operation: Stable operation name such as ``experiment.update``.
        actor_name: Display name of the principal that authored the change.
        actor_principal_id: Principal identifier, when the actor was registered.
        reason: Client-supplied reason, when the operation takes one.
        request_id: HTTP request correlation identifier.
        receipt_id: Command receipt the change was committed with.
        before_snapshot: Changed fields before the change; null for a creation.
        after_snapshot: Changed fields after the change.
        record_revision: Experiment record revision after the change.
        context_revision: Experiment context revision after the change.
        digest: SHA-256 of the canonical operation, snapshots and revisions.
        audit_log_id: Audit chain row written in the same transaction.
        created_at: Database time of the change.
    """

    __tablename__ = "experiment_changes"
    __table_args__ = (
        UniqueConstraint(
            "experiment_id", "record_revision", name="uq_experiment_changes_experiment_revision"
        ),
        UniqueConstraint(
            "id",
            "experiment_id",
            "workspace_id",
            name="uq_experiment_changes_id_experiment_workspace",
        ),
        CheckConstraint(
            "record_revision > 0", name="chk_experiment_changes_record_revision_positive"
        ),
        CheckConstraint(
            "context_revision >= 0", name="chk_experiment_changes_context_revision_nonnegative"
        ),
        CheckConstraint("char_length(digest) = 64", name="chk_experiment_changes_digest_length"),
        ForeignKeyConstraint(
            ["experiment_id", "workspace_id"],
            ["experiments.id", "experiments.workspace_id"],
            name="experiment_changes_experiment_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["receipt_id", "experiment_id", "workspace_id"],
            [
                "command_receipt_experiments.receipt_id",
                "command_receipt_experiments.experiment_id",
                "command_receipt_experiments.workspace_id",
            ],
            name="experiment_changes_receipt_id_fkey",
            ondelete="NO ACTION",
            deferrable=True,
            initially="DEFERRED",
        ),
        Index("idx_experiment_changes_experiment_created", "experiment_id", "created_at"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    experiment_id = Column(UUID(as_uuid=True), nullable=False)
    operation = Column(String(60), nullable=False)
    actor_name = Column(String(255), nullable=False)
    actor_principal_id = Column(UUID(as_uuid=True), nullable=True)
    reason = Column(Text, nullable=True)
    request_id = Column(String(64), nullable=True)
    receipt_id = Column(UUID(as_uuid=True), nullable=True)
    before_snapshot = Column(JSONB, nullable=True)
    after_snapshot = Column(JSONB, nullable=False)
    record_revision = Column(BigInteger, nullable=False)
    context_revision = Column(BigInteger, nullable=False)
    digest = Column(String(64), nullable=False)
    audit_log_id = Column(BigInteger, nullable=True)
    created_at = Column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )


class ExperimentDesignUnit(Base):
    """Planned slot in a study, with at most one current run execution.

    A database constraint trigger requires ``current_run_id`` to name a run whose home
    is this experiment, on both the unit side and the run side of a change. A retired
    unit holds no binding; history stays in ``ExperimentUnitBinding``.

    Attributes:
        id: Primary key UUID.
        workspace_id: Workspace of the experiment.
        experiment_id: Owning experiment.
        current_run_id: Run currently executing this slot, if any.
        label: Optional human label; backfilled units have none.
        position: Display order within the experiment, from 1.
        sample_role: ``SampleRole`` declaration.
        design_role: ``DesignRole`` declaration.
        replicate_kind: ``ReplicateKind`` declaration.
        block_label: Declared block.
        replicate_group: Declared replicate group.
        placement: Optional physical placement; unique among active units.
        note: Free-text note.
        retired_at: When the slot was retired, else null.
        created_at: Timestamp of creation.
        updated_at: Timestamp of last modification.
    """

    __tablename__ = "experiment_design_units"
    __table_args__ = (
        UniqueConstraint(
            "id",
            "experiment_id",
            "workspace_id",
            name="uq_experiment_design_units_id_experiment_workspace",
        ),
        CheckConstraint(
            vocabulary_check("sample_role", SampleRole),
            name="chk_experiment_design_units_sample_role",
        ),
        CheckConstraint(
            vocabulary_check("design_role", DesignRole),
            name="chk_experiment_design_units_design_role",
        ),
        CheckConstraint(
            vocabulary_check("replicate_kind", ReplicateKind),
            name="chk_experiment_design_units_replicate_kind",
        ),
        CheckConstraint("position > 0", name="chk_experiment_design_units_position_positive"),
        CheckConstraint(
            "retired_at IS NULL OR current_run_id IS NULL",
            name="chk_experiment_design_units_retired_unbound",
        ),
        ForeignKeyConstraint(
            ["experiment_id", "workspace_id"],
            ["experiments.id", "experiments.workspace_id"],
            name="experiment_design_units_experiment_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["current_run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="experiment_design_units_current_run_id_fkey",
            ondelete="SET NULL",
            info={"postgresql_set_null_columns": ("current_run_id",)},
        ),
        Index(
            "uq_experiment_design_units_current_run",
            "current_run_id",
            unique=True,
            postgresql_where=text("current_run_id IS NOT NULL"),
        ),
        Index(
            "uq_experiment_design_units_active_placement",
            "experiment_id",
            "placement",
            unique=True,
            postgresql_where=text("retired_at IS NULL AND placement IS NOT NULL"),
        ),
        Index("idx_experiment_design_units_experiment_position", "experiment_id", "position"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    experiment_id = Column(UUID(as_uuid=True), nullable=False)
    current_run_id = Column(UUID(as_uuid=True), nullable=True)
    label = Column(String(120), nullable=True)
    position = Column(Integer, nullable=False)
    sample_role = Column(String(20), nullable=False, server_default=SampleRole.UNCLASSIFIED.value)
    design_role = Column(String(20), nullable=False, server_default=DesignRole.UNSPECIFIED.value)
    replicate_kind = Column(
        String(20), nullable=False, server_default=ReplicateKind.UNSPECIFIED.value
    )
    block_label = Column(String(120), nullable=True)
    replicate_group = Column(String(120), nullable=True)
    placement = Column(String(120), nullable=True)
    note = Column(Text, nullable=True)
    retired_at = Column(TIMESTAMP(timezone=True), nullable=True)
    created_at = Column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at = Column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
        onupdate=text("CURRENT_TIMESTAMP"),
    )


class ExperimentUnitBinding(Base):
    """Interval during which one run executed one planned unit.

    An open interval (``unbound_at`` null) mirrors the unit's ``current_run_id``. A null
    ``bound_at`` marks a binding that predates authored history, so no time is invented.

    Attributes:
        id: Primary key UUID.
        workspace_id: Workspace of the experiment.
        experiment_id: Owning experiment.
        unit_id: Planned unit.
        run_id: Run that executed the unit.
        bound_at: When the binding was authored, or null when it predates history.
        unbound_at: When the binding ended, else null while current.
        bound_change_id: Change that created the binding, when authored.
        unbound_change_id: Change that ended the binding.
        created_at: Timestamp of row creation.
    """

    __tablename__ = "experiment_unit_bindings"
    __table_args__ = (
        CheckConstraint(
            "unbound_at IS NULL OR bound_at IS NULL OR unbound_at >= bound_at",
            name="chk_experiment_unit_bindings_interval",
        ),
        CheckConstraint(
            "(unbound_at IS NULL) = (unbound_change_id IS NULL)",
            name="chk_experiment_unit_bindings_unbound_change",
        ),
        CheckConstraint(
            "bound_at IS NOT NULL OR bound_change_id IS NULL",
            name="chk_experiment_unit_bindings_bound_change",
        ),
        ForeignKeyConstraint(
            ["unit_id", "experiment_id", "workspace_id"],
            [
                "experiment_design_units.id",
                "experiment_design_units.experiment_id",
                "experiment_design_units.workspace_id",
            ],
            name="experiment_unit_bindings_unit_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="experiment_unit_bindings_run_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["bound_change_id", "experiment_id", "workspace_id"],
            [
                "experiment_changes.id",
                "experiment_changes.experiment_id",
                "experiment_changes.workspace_id",
            ],
            name="experiment_unit_bindings_bound_change_id_fkey",
            ondelete="NO ACTION",
            deferrable=True,
            initially="DEFERRED",
        ),
        ForeignKeyConstraint(
            ["unbound_change_id", "experiment_id", "workspace_id"],
            [
                "experiment_changes.id",
                "experiment_changes.experiment_id",
                "experiment_changes.workspace_id",
            ],
            name="experiment_unit_bindings_unbound_change_id_fkey",
            ondelete="NO ACTION",
            deferrable=True,
            initially="DEFERRED",
        ),
        Index(
            "uq_experiment_unit_bindings_open_unit",
            "unit_id",
            unique=True,
            postgresql_where=text("unbound_at IS NULL"),
        ),
        Index(
            "uq_experiment_unit_bindings_open_run",
            "run_id",
            unique=True,
            postgresql_where=text("unbound_at IS NULL"),
        ),
        Index("idx_experiment_unit_bindings_run_id", "run_id"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    experiment_id = Column(UUID(as_uuid=True), nullable=False)
    unit_id = Column(UUID(as_uuid=True), nullable=False)
    run_id = Column(UUID(as_uuid=True), nullable=False)
    bound_at = Column(TIMESTAMP(timezone=True), nullable=True)
    unbound_at = Column(TIMESTAMP(timezone=True), nullable=True)
    bound_change_id = Column(UUID(as_uuid=True), nullable=True)
    unbound_change_id = Column(UUID(as_uuid=True), nullable=True)
    created_at = Column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )


class FactorDefinition(Base):
    """Stable identity of a study factor; its content lives in immutable versions.

    The active definition is the highest ``FactorDefinitionVersion.version`` while the
    factor is not retired. A referenced factor is retired, never deleted.

    Attributes:
        id: Primary key UUID.
        workspace_id: Workspace of the experiment.
        experiment_id: Owning experiment.
        name: Current name; unique among the experiment's active factors.
        position: Display order within the experiment, from 1.
        kind: ``FactorKind`` fixed for the factor's lifetime.
        retired_at: When the factor was retired, else null.
        created_at: Timestamp of creation.
        updated_at: Timestamp of last modification.
    """

    __tablename__ = "factor_definitions"
    __table_args__ = (
        UniqueConstraint(
            "id",
            "experiment_id",
            "workspace_id",
            name="uq_factor_definitions_id_experiment_workspace",
        ),
        CheckConstraint(vocabulary_check("kind", FactorKind), name="chk_factor_definitions_kind"),
        CheckConstraint("position > 0", name="chk_factor_definitions_position_positive"),
        ForeignKeyConstraint(
            ["experiment_id", "workspace_id"],
            ["experiments.id", "experiments.workspace_id"],
            name="factor_definitions_experiment_id_fkey",
            ondelete="CASCADE",
        ),
        Index(
            "uq_factor_definitions_active_name",
            "experiment_id",
            "name",
            unique=True,
            postgresql_where=text("retired_at IS NULL"),
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    experiment_id = Column(UUID(as_uuid=True), nullable=False)
    name = Column(String(120), nullable=False)
    position = Column(Integer, nullable=False)
    kind = Column(String(20), nullable=False)
    retired_at = Column(TIMESTAMP(timezone=True), nullable=True)
    created_at = Column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at = Column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
        onupdate=text("CURRENT_TIMESTAMP"),
    )


class FactorDefinitionVersion(Base):
    """Immutable content of one factor at one version; assignments pin the version they used.

    A numeric version names a canonical unit or is explicitly dimensionless; a categorical
    version declares its approved levels. A database trigger refuses updates.

    Attributes:
        id: Primary key UUID.
        workspace_id: Workspace of the experiment.
        experiment_id: Owning experiment.
        factor_id: Stable factor identity.
        version: Version number within the factor, from 1.
        name: Factor name at this version.
        kind: ``FactorKind`` of this version, equal to the factor's kind.
        unit_id: Canonical unit for a numeric factor with a dimension.
        dimensionless: True for a numeric factor declared without a unit.
        levels: JSON array of declared levels; required for a categorical factor.
        change_id: Change that authored this version.
        created_at: Timestamp of creation.
    """

    __tablename__ = "factor_definition_versions"
    __table_args__ = (
        UniqueConstraint(
            "factor_id", "version", name="uq_factor_definition_versions_factor_version"
        ),
        UniqueConstraint(
            "id",
            "factor_id",
            "experiment_id",
            "workspace_id",
            name="uq_factor_definition_versions_id_factor_experiment_workspace",
        ),
        CheckConstraint("version > 0", name="chk_factor_definition_versions_version_positive"),
        CheckConstraint(
            vocabulary_check("kind", FactorKind), name="chk_factor_definition_versions_kind"
        ),
        CheckConstraint(
            "(kind = 'numeric' AND (unit_id IS NULL) = dimensionless AND levels IS NULL) OR "
            "(kind = 'categorical' AND unit_id IS NULL AND NOT dimensionless "
            "AND levels IS NOT NULL)",
            name="chk_factor_definition_versions_kind_shape",
        ),
        CheckConstraint(
            "levels IS NULL OR jsonb_typeof(levels) = 'array'",
            name="chk_factor_definition_versions_levels_array",
        ),
        ForeignKeyConstraint(
            ["factor_id", "experiment_id", "workspace_id"],
            [
                "factor_definitions.id",
                "factor_definitions.experiment_id",
                "factor_definitions.workspace_id",
            ],
            name="factor_definition_versions_factor_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["change_id", "experiment_id", "workspace_id"],
            [
                "experiment_changes.id",
                "experiment_changes.experiment_id",
                "experiment_changes.workspace_id",
            ],
            name="factor_definition_versions_change_id_fkey",
            ondelete="NO ACTION",
            deferrable=True,
            initially="DEFERRED",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    experiment_id = Column(UUID(as_uuid=True), nullable=False)
    factor_id = Column(UUID(as_uuid=True), nullable=False)
    version = Column(Integer, nullable=False)
    name = Column(String(120), nullable=False)
    kind = Column(String(20), nullable=False)
    unit_id = Column(
        UUID(as_uuid=True),
        ForeignKey("units.id", ondelete="RESTRICT"),
        nullable=True,
    )
    dimensionless = Column(Boolean, nullable=False, server_default=text("false"))
    levels = Column(JSONB, nullable=True)
    change_id = Column(UUID(as_uuid=True), nullable=True)
    created_at = Column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )


class ConditionAssignment(Base):
    """Planned or recorded value of one factor for one planned unit.

    Exactly one typed value is set; a missing value is an absent row, never zero. A
    database trigger requires the value column to match the pinned version's kind and a
    categorical value to be one of that version's declared levels. A correction supersedes
    the row instead of rewriting it.

    Attributes:
        id: Primary key UUID.
        workspace_id: Workspace of the experiment.
        experiment_id: Owning experiment.
        unit_id: Planned unit the value applies to.
        factor_id: Stable factor identity.
        factor_version_id: Factor version the value was authored against.
        kind: ``ConditionKind``; planned and recorded values coexist.
        value_numeric: Finite decimal for a numeric factor.
        value_categorical: Approved level for a categorical factor.
        provenance: Where a recorded value came from; required when recorded.
        reason: Why a recorded value was entered or corrected.
        actor_name: Display name of the authoring principal.
        actor_principal_id: Principal identifier, when registered.
        change_id: Change that authored this row.
        superseded_at: When a correction replaced this row, else null while current.
        superseded_by_change_id: Change that superseded this row.
        created_at: Timestamp of creation.
    """

    __tablename__ = "condition_assignments"
    __table_args__ = (
        CheckConstraint(
            vocabulary_check("kind", ConditionKind), name="chk_condition_assignments_kind"
        ),
        CheckConstraint(
            "(value_numeric IS NULL) <> (value_categorical IS NULL)",
            name="chk_condition_assignments_one_value",
        ),
        # PostgreSQL numeric treats NaN as equal to NaN, so it can be excluded explicitly.
        CheckConstraint(
            "value_numeric IS NULL OR value_numeric NOT IN "
            "('NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric)",
            name="chk_condition_assignments_numeric_finite",
        ),
        CheckConstraint(
            "value_numeric IS NULL OR (scale(value_numeric) <= 18 AND "
            "length(replace(abs(value_numeric)::text, '.', '')) <= 38)",
            name="chk_condition_assignments_numeric_precision",
        ),
        CheckConstraint(
            "kind <> 'recorded' OR provenance IS NOT NULL",
            name="chk_condition_assignments_recorded_provenance",
        ),
        CheckConstraint(
            "kind = 'recorded' OR (provenance IS NULL AND reason IS NULL)",
            name="chk_condition_assignments_planned_no_provenance",
        ),
        CheckConstraint(
            "(superseded_at IS NULL) = (superseded_by_change_id IS NULL)",
            name="chk_condition_assignments_superseded_change",
        ),
        ForeignKeyConstraint(
            ["unit_id", "experiment_id", "workspace_id"],
            [
                "experiment_design_units.id",
                "experiment_design_units.experiment_id",
                "experiment_design_units.workspace_id",
            ],
            name="condition_assignments_unit_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["factor_version_id", "factor_id", "experiment_id", "workspace_id"],
            [
                "factor_definition_versions.id",
                "factor_definition_versions.factor_id",
                "factor_definition_versions.experiment_id",
                "factor_definition_versions.workspace_id",
            ],
            name="condition_assignments_factor_version_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["change_id", "experiment_id", "workspace_id"],
            [
                "experiment_changes.id",
                "experiment_changes.experiment_id",
                "experiment_changes.workspace_id",
            ],
            name="condition_assignments_change_id_fkey",
            ondelete="NO ACTION",
            deferrable=True,
            initially="DEFERRED",
        ),
        ForeignKeyConstraint(
            ["superseded_by_change_id", "experiment_id", "workspace_id"],
            [
                "experiment_changes.id",
                "experiment_changes.experiment_id",
                "experiment_changes.workspace_id",
            ],
            name="condition_assignments_superseded_by_change_id_fkey",
            ondelete="NO ACTION",
            deferrable=True,
            initially="DEFERRED",
        ),
        Index(
            "uq_condition_assignments_current",
            "unit_id",
            "factor_id",
            "kind",
            unique=True,
            postgresql_where=text("superseded_at IS NULL"),
        ),
        Index("idx_condition_assignments_factor_id", "factor_id"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    experiment_id = Column(UUID(as_uuid=True), nullable=False)
    unit_id = Column(UUID(as_uuid=True), nullable=False)
    factor_id = Column(UUID(as_uuid=True), nullable=False)
    factor_version_id = Column(UUID(as_uuid=True), nullable=False)
    kind = Column(String(20), nullable=False)
    value_numeric = Column(Numeric(), nullable=True)
    value_categorical = Column(String(120), nullable=True)
    provenance = Column(Text, nullable=True)
    reason = Column(Text, nullable=True)
    actor_name = Column(String(255), nullable=False)
    actor_principal_id = Column(UUID(as_uuid=True), nullable=True)
    change_id = Column(UUID(as_uuid=True), nullable=False)
    superseded_at = Column(TIMESTAMP(timezone=True), nullable=True)
    superseded_by_change_id = Column(UUID(as_uuid=True), nullable=True)
    created_at = Column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )


class ResponseObjective(StrEnum):
    """Presentation and eligibility context of a response; never a numerical method."""

    DESCRIPTIVE = "descriptive"
    MAXIMIZE = "maximize"
    MINIMIZE = "minimize"
    TARGET = "target"
    WITHIN_RANGE = "within_range"


class ResponseJobState(StrEnum):
    """Public lifecycle of one explicit scalar computation request."""

    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


RESPONSE_JOB_TERMINAL_STATES = frozenset(
    {ResponseJobState.SUCCEEDED, ResponseJobState.FAILED, ResponseJobState.CANCELLED}
)

INITIATING_AUTHORITY_CHECK = (
    "(credential_kind = 'session' AND principal_type = 'user' AND session_id IS NOT NULL "
    "AND credential_expires_at IS NOT NULL AND api_key_fingerprint IS NULL) OR "
    "(credential_kind = 'api_key' AND principal_type = 'service' AND session_id IS NULL "
    "AND credential_expires_at IS NULL AND api_key_fingerprint IS NOT NULL "
    "AND api_key_fingerprint ~ '^[0-9a-f]{64}$') OR "
    "(credential_kind = 'development' AND session_id IS NULL "
    "AND credential_expires_at IS NULL AND api_key_fingerprint IS NULL)"
)


class PilotCatalogueRegistration(Base):
    """One operator-registered reviewed pilot catalogue plan, pinned to the inspected catalogue.

    Registration is a trusted host operation; the plan's reviewer field is a recorded
    human-review assertion and grants nothing. Rows are immutable.

    Attributes:
        id: Registration identity pinned by jobs and current result pointers.
        plan: Canonical validated ``PilotCataloguePlan`` JSON.
        plan_digest: SHA-256 of the canonical plan; unique.
        catalogue_digest: Digest of the catalogue content the plan was validated against.
        catalogue_epoch: Shared catalogue epoch read last during validation.
        reviewer: Reviewer named in the plan.
        reviewed_at: Review instant named in the plan.
        operator_actor: Operator identity that registered the plan.
        audit_log_id: Strict global audit row committed with the registration.
        registered_at: Database registration time.
    """

    __tablename__ = "pilot_catalogue_registrations"
    __table_args__ = (
        UniqueConstraint("plan_digest", name="uq_pilot_catalogue_registrations_plan"),
        CheckConstraint(
            "plan_digest ~ '^[0-9a-f]{64}$' AND catalogue_digest ~ '^[0-9a-f]{64}$'",
            name="chk_pilot_catalogue_registrations_digests",
        ),
        CheckConstraint(
            "jsonb_typeof(plan) = 'object' AND octet_length(plan::text) <= 1048576",
            name="chk_pilot_catalogue_registrations_plan",
        ),
        CheckConstraint(
            "catalogue_epoch >= 0", name="chk_pilot_catalogue_registrations_epoch"
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    plan = Column(JSONB, nullable=False)
    plan_digest = Column(String(64), nullable=False)
    catalogue_digest = Column(String(64), nullable=False)
    catalogue_epoch = Column(BigInteger, nullable=False)
    reviewer = Column(String(255), nullable=False)
    reviewed_at = Column(TIMESTAMP(timezone=True), nullable=False)
    operator_actor = Column(String(255), nullable=False)
    audit_log_id = Column(BigInteger, nullable=False)
    registered_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class ActivePilotCataloguePlan(Base):
    """Singleton control row naming the registration that admits new scalar work.

    The migration installs the row with no registration; there is no seeded or implicit
    active plan. ``control_revision`` advances by exactly one per change and is read under
    a shared lock by admission and final publication.

    Attributes:
        id: Retained singleton identity, always one.
        registration_id: Active registration, or null while nothing is activated.
        control_revision: Monotonic activation counter.
        changed_at: Time of the last activation change.
    """

    __tablename__ = "active_pilot_catalogue_plan"
    __table_args__ = (
        CheckConstraint("id = 1", name="chk_active_pilot_catalogue_plan_singleton"),
        CheckConstraint(
            "control_revision >= 0", name="chk_active_pilot_catalogue_plan_revision"
        ),
    )

    id = Column(SmallInteger, primary_key=True, autoincrement=False)
    registration_id = Column(
        UUID(as_uuid=True),
        ForeignKey("pilot_catalogue_registrations.id", ondelete="RESTRICT"),
        nullable=True,
    )
    control_revision = Column(BigInteger, nullable=False, server_default=text("0"))
    changed_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class ExperimentResponseDefinition(Base):
    """Stable identity of one study response; its numerical spec lives in immutable versions.

    The active spec is the highest ``ExperimentResponseSpecVersion.version``. Among an
    experiment's non-retired responses exactly one is primary, enforced at commit. A
    referenced response is retired, never deleted.

    Attributes:
        id: Primary key UUID.
        workspace_id: Workspace of the experiment.
        experiment_id: Owning experiment.
        label: Current label; unique among the experiment's active responses.
        position: Display order within the experiment, from 1.
        objective: ``ResponseObjective`` presentation context.
        target_value: Finite target for the ``target`` objective only.
        range_low: Finite lower bound for ``within_range`` only.
        range_high: Finite upper bound for ``within_range`` only.
        is_primary: Whether this is the experiment's primary response.
        retired_at: When the response was retired, else null.
        created_at: Timestamp of creation.
        updated_at: Timestamp of last modification.
    """

    __tablename__ = "experiment_response_definitions"
    __table_args__ = (
        UniqueConstraint(
            "id",
            "experiment_id",
            "workspace_id",
            name="uq_experiment_response_definitions_id_experiment_workspace",
        ),
        CheckConstraint(
            vocabulary_check("objective", ResponseObjective),
            name="chk_experiment_response_definitions_objective",
        ),
        CheckConstraint(
            "char_length(btrim(label)) > 0", name="chk_experiment_response_definitions_label"
        ),
        CheckConstraint("position > 0", name="chk_experiment_response_definitions_position"),
        CheckConstraint(
            "(objective = 'target') = (target_value IS NOT NULL) AND "
            "(objective = 'within_range') = (range_low IS NOT NULL AND range_high IS NOT NULL) "
            "AND (objective = 'within_range' OR (range_low IS NULL AND range_high IS NULL))",
            name="chk_experiment_response_definitions_objective_values",
        ),
        CheckConstraint(
            "(target_value IS NULL OR target_value <> 'NaN'::numeric) AND "
            "(range_low IS NULL OR range_low <> 'NaN'::numeric) AND "
            "(range_high IS NULL OR (range_high <> 'NaN'::numeric AND range_low <= range_high))",
            name="chk_experiment_response_definitions_finite",
        ),
        CheckConstraint(
            "NOT is_primary OR retired_at IS NULL",
            name="chk_experiment_response_definitions_primary_active",
        ),
        ForeignKeyConstraint(
            ["experiment_id", "workspace_id"],
            ["experiments.id", "experiments.workspace_id"],
            name="experiment_response_definitions_experiment_id_fkey",
            ondelete="CASCADE",
        ),
        Index(
            "uq_experiment_response_definitions_active_label",
            "experiment_id",
            "label",
            unique=True,
            postgresql_where=text("retired_at IS NULL"),
        ),
        Index(
            "uq_experiment_response_definitions_primary",
            "experiment_id",
            unique=True,
            postgresql_where=text("is_primary AND retired_at IS NULL"),
        ),
        Index(
            "idx_experiment_response_definitions_experiment_position",
            "experiment_id",
            "position",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    experiment_id = Column(UUID(as_uuid=True), nullable=False)
    label = Column(String(120), nullable=False)
    position = Column(Integer, nullable=False)
    objective = Column(String(20), nullable=False)
    target_value = Column(Numeric, nullable=True)
    range_low = Column(Numeric, nullable=True)
    range_high = Column(Numeric, nullable=True)
    is_primary = Column(Boolean, nullable=False, server_default=text("false"))
    retired_at = Column(TIMESTAMP(timezone=True), nullable=True)
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updated_at = Column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
        onupdate=text("CURRENT_TIMESTAMP"),
    )


class ExperimentResponseSpecVersion(Base):
    """Immutable effective ``ScientificSpecV1`` of one response at one version.

    Jobs and current result pointers pin the version they used. A database trigger
    refuses updates; the experiment cascade is the only deletion path.

    Attributes:
        id: Primary key UUID.
        workspace_id: Workspace of the experiment.
        experiment_id: Owning experiment.
        response_id: Stable response identity.
        version: Version number within the response, from 1.
        spec: Canonical effective specification JSON with every default applied.
        spec_digest: SHA-256 of the canonical spec JSON.
        method: Method name copied from the spec calculation.
        metric_id: Catalogue metric the spec selects.
        output_unit_id: Requested output unit, or null for an explicit dimensionless identity.
        output_dimensionless: Whether the output identity is explicitly dimensionless.
        change_id: Authored change that created this version.
        created_at: Timestamp of creation.
    """

    __tablename__ = "experiment_response_spec_versions"
    __table_args__ = (
        UniqueConstraint(
            "response_id", "version", name="uq_experiment_response_spec_versions_version"
        ),
        UniqueConstraint(
            "id",
            "response_id",
            "experiment_id",
            "workspace_id",
            name="uq_response_spec_versions_identity",
        ),
        CheckConstraint("version > 0", name="chk_experiment_response_spec_versions_version"),
        CheckConstraint(
            "spec_digest ~ '^[0-9a-f]{64}$'",
            name="chk_experiment_response_spec_versions_digest",
        ),
        CheckConstraint(
            "jsonb_typeof(spec) = 'object' AND octet_length(spec::text) <= 65536",
            name="chk_experiment_response_spec_versions_spec",
        ),
        CheckConstraint(
            "(output_unit_id IS NULL) = output_dimensionless",
            name="chk_experiment_response_spec_versions_output_identity",
        ),
        ForeignKeyConstraint(
            ["response_id", "experiment_id", "workspace_id"],
            [
                "experiment_response_definitions.id",
                "experiment_response_definitions.experiment_id",
                "experiment_response_definitions.workspace_id",
            ],
            name="experiment_response_spec_versions_response_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["change_id", "experiment_id", "workspace_id"],
            [
                "experiment_changes.id",
                "experiment_changes.experiment_id",
                "experiment_changes.workspace_id",
            ],
            name="experiment_response_spec_versions_change_id_fkey",
            deferrable=True,
            initially="DEFERRED",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    experiment_id = Column(UUID(as_uuid=True), nullable=False)
    response_id = Column(UUID(as_uuid=True), nullable=False)
    version = Column(Integer, nullable=False)
    spec = Column(JSONB, nullable=False)
    spec_digest = Column(String(64), nullable=False)
    method = Column(String(30), nullable=False)
    metric_id = Column(
        UUID(as_uuid=True),
        ForeignKey("measurement_types.id", ondelete="RESTRICT"),
        nullable=False,
    )
    output_unit_id = Column(
        UUID(as_uuid=True), ForeignKey("units.id", ondelete="RESTRICT"), nullable=True
    )
    output_dimensionless = Column(Boolean, nullable=False, server_default=text("false"))
    change_id = Column(UUID(as_uuid=True), nullable=False)
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class ScientificWorkspaceControl(Base):
    """Lazily created per-workspace row that serializes scientific admission and claims.

    Attributes:
        workspace_id: Workspace whose queue, active-slot and preparation counts it guards.
        created_at: Time the row was first needed.
    """

    __tablename__ = "scientific_workspace_control"

    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), primary_key=True
    )
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class ScientificPreparationAdmission(Base):
    """One admitted interactive preparation slot with an absolute expiry.

    Attributes:
        id: Admission identity.
        workspace_id: Workspace whose per-minute and concurrent limits apply.
        principal_id: Principal whose per-minute and concurrent limits apply.
        token: Caller-held token proving this admission.
        admitted_at: Admission time, counted against the previous 60 seconds.
        expires_at: Absolute expiry after which the slot no longer counts.
        finished_at: Explicit completion, releasing the slot early.
    """

    __tablename__ = "scientific_preparation_admissions"
    __table_args__ = (
        UniqueConstraint("token", name="uq_scientific_preparation_admissions_token"),
        CheckConstraint(
            "expires_at > admitted_at AND (finished_at IS NULL OR finished_at >= admitted_at)",
            name="chk_scientific_preparation_admissions_times",
        ),
        Index(
            "idx_scientific_preparation_admissions_workspace",
            "workspace_id",
            "admitted_at",
        ),
        Index(
            "idx_scientific_preparation_admissions_principal",
            "principal_id",
            "admitted_at",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    principal_id = Column(UUID(as_uuid=True), nullable=False)
    token = Column(UUID(as_uuid=True), nullable=False)
    admitted_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    expires_at = Column(TIMESTAMP(timezone=True), nullable=False)
    finished_at = Column(TIMESTAMP(timezone=True), nullable=True)


class ScientificPreviewAttempt(Base):
    """One contained evaluation of an unsaved response spec, bound to a real admission.

    The row is the whole durable trace of a preview: no definition, spec version,
    execution, result, manifest or job is ever written for one. It occupies the
    admission's execution slot until the child's exit and the absence of its registered
    scientific backend are both proven, which outlasts the admission's logical expiry.
    The payload is the bounded ephemeral output the route releases once and then clears.

    Attributes:
        id: Preview identity.
        admission_id: Preparation admission whose slot this preview holds.
        workspace_id: Workspace whose data the child may read.
        principal_id: Principal that requested the preview.
        principal_type: Whether that principal is a user or a service.
        actor_name: Display name the request was made under.
        credential_kind: Credential class the request was verified with.
        session_id: Session the request was made from, for session credentials.
        credential_expires_at: Expiry of that session credential.
        api_key_fingerprint: Digest of the API key hash, for service credentials.
        experiment_id: Study the request named.
        run_id: The single explicitly selected run.
        token: Fence token every write about this preview must name.
        request: The accepted request body, read once by the contained child.
        request_digest: Canonical digest of the accepted request body.
        spec_digest: Canonical digest of the effective specification.
        plan_registration_id: Trusted catalogue plan pinned at admission.
        deadline_at: Absolute deadline from admission; never renewed.
        created_at: When the request was admitted.
        claimed_at: When the preview consumer took the request.
        service_instance_id: Preview consumer service instance that claimed it.
        host_boot_id: Kernel boot identity of the claiming host.
        pid_namespace_inode: PID namespace of the claiming consumer.
        supervisor_pid: Claiming preview supervisor process.
        supervisor_start_ticks: Kernel start ticks of that supervisor.
        child_pid: Contained child process, once its identity is verified.
        child_start_ticks: Kernel start ticks of that child.
        backend_pid: Registered scientific database backend, while a snapshot is open.
        backend_start: Start time of that backend.
        backend_application_name: Application name that backend carries.
        cancel_requested_at: When caller disconnect or revocation reached this preview.
        finished_at: When the preview stopped doing work.
        terminal_reason: Closed reason the preview ended.
        payload: Bounded ephemeral preview output, cleared once released to its caller.
        payload_bytes: Serialised length of that payload.
        exit_confirmed_at: When the child's exit was verified through its pidfd.
        released_at: When the admission slot was released.
    """

    __tablename__ = "scientific_preview_attempts"
    __table_args__ = (
        UniqueConstraint("token", name="uq_scientific_preview_attempts_token"),
        UniqueConstraint("admission_id", name="uq_scientific_preview_attempts_admission"),
        CheckConstraint(
            "request_digest ~ '^[0-9a-f]{64}$' AND spec_digest ~ '^[0-9a-f]{64}$'",
            name="chk_scientific_preview_attempts_digests",
        ),
        CheckConstraint(
            "jsonb_typeof(request) = 'object' AND octet_length(request::text) <= 65536",
            name="chk_scientific_preview_attempts_request",
        ),
        CheckConstraint(
            "deadline_at > created_at",
            name="chk_scientific_preview_attempts_deadline",
        ),
        CheckConstraint(
            "principal_type IN ('user','service')",
            name="chk_scientific_preview_attempts_principal",
        ),
        CheckConstraint(
            "(credential_kind = 'session' AND principal_type = 'user' "
            "AND session_id IS NOT NULL AND credential_expires_at IS NOT NULL "
            "AND api_key_fingerprint IS NULL) OR "
            "(credential_kind = 'api_key' AND principal_type = 'service' "
            "AND session_id IS NULL AND credential_expires_at IS NULL "
            "AND api_key_fingerprint IS NOT NULL "
            "AND api_key_fingerprint ~ '^[0-9a-f]{64}$') OR "
            "(credential_kind = 'development' AND session_id IS NULL "
            "AND credential_expires_at IS NULL AND api_key_fingerprint IS NULL)",
            name="chk_scientific_preview_attempts_authority",
        ),
        CheckConstraint(
            "(claimed_at IS NULL) = (service_instance_id IS NULL) "
            "AND (claimed_at IS NULL) = (host_boot_id IS NULL) "
            "AND (claimed_at IS NULL) = (pid_namespace_inode IS NULL) "
            "AND (claimed_at IS NULL) = (supervisor_pid IS NULL) "
            "AND (claimed_at IS NULL) = (supervisor_start_ticks IS NULL) "
            "AND (pid_namespace_inode IS NULL OR pid_namespace_inode > 0) "
            "AND (supervisor_pid IS NULL OR supervisor_pid > 0) "
            "AND (supervisor_start_ticks IS NULL OR supervisor_start_ticks >= 0) "
            "AND (child_pid IS NULL) = (child_start_ticks IS NULL) "
            "AND (child_pid IS NULL OR child_pid > 0) "
            "AND (child_pid IS NULL OR claimed_at IS NOT NULL)",
            name="chk_scientific_preview_attempts_process",
        ),
        CheckConstraint(
            "(backend_pid IS NULL) = (backend_start IS NULL) "
            "AND (backend_pid IS NULL) = (backend_application_name IS NULL)",
            name="chk_scientific_preview_attempts_backend",
        ),
        CheckConstraint(
            "(finished_at IS NULL) = (terminal_reason IS NULL) "
            "AND (released_at IS NULL OR (finished_at IS NOT NULL "
            "AND exit_confirmed_at IS NOT NULL AND backend_pid IS NULL)) "
            "AND (exit_confirmed_at IS NULL OR finished_at IS NOT NULL)",
            name="chk_scientific_preview_attempts_terminal",
        ),
        CheckConstraint(
            "(payload IS NULL) = (payload_bytes IS NULL) "
            "AND (payload IS NULL OR (jsonb_typeof(payload) = 'object' "
            "AND payload_bytes > 0 AND payload_bytes <= 5242880 "
            "AND octet_length(payload::text) <= 5242880)) "
            "AND (payload IS NULL OR finished_at IS NOT NULL)",
            name="chk_scientific_preview_attempts_payload",
        ),
        ForeignKeyConstraint(
            ["admission_id"],
            ["scientific_preparation_admissions.id"],
            name="scientific_preview_attempts_admission_id_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["experiment_id", "workspace_id"],
            ["experiments.id", "experiments.workspace_id"],
            name="scientific_preview_attempts_experiment_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="scientific_preview_attempts_run_id_fkey",
            ondelete="NO ACTION",
        ),
        Index(
            "idx_scientific_preview_attempts_pending",
            "created_at",
            postgresql_where=text("claimed_at IS NULL AND finished_at IS NULL"),
        ),
        Index(
            "idx_scientific_preview_attempts_unreleased",
            "workspace_id",
            postgresql_where=text("released_at IS NULL"),
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    admission_id = Column(UUID(as_uuid=True), nullable=False)
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    principal_id = Column(UUID(as_uuid=True), nullable=False)
    principal_type = Column(String(10), nullable=False)
    actor_name = Column(String(255), nullable=False)
    credential_kind = Column(String(12), nullable=False)
    session_id = Column(UUID(as_uuid=True), nullable=True)
    credential_expires_at = Column(TIMESTAMP(timezone=True), nullable=True)
    api_key_fingerprint = Column(String(64), nullable=True)
    experiment_id = Column(UUID(as_uuid=True), nullable=False)
    run_id = Column(UUID(as_uuid=True), nullable=False)
    token = Column(UUID(as_uuid=True), nullable=False)
    request = Column(JSONB, nullable=False)
    request_digest = Column(String(64), nullable=False)
    spec_digest = Column(String(64), nullable=False)
    plan_registration_id = Column(
        UUID(as_uuid=True),
        ForeignKey("pilot_catalogue_registrations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    deadline_at = Column(TIMESTAMP(timezone=True), nullable=False)
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    claimed_at = Column(TIMESTAMP(timezone=True), nullable=True)
    service_instance_id = Column(UUID(as_uuid=True), nullable=True)
    host_boot_id = Column(UUID(as_uuid=True), nullable=True)
    pid_namespace_inode = Column(BigInteger, nullable=True)
    supervisor_pid = Column(Integer, nullable=True)
    supervisor_start_ticks = Column(BigInteger, nullable=True)
    child_pid = Column(Integer, nullable=True)
    child_start_ticks = Column(BigInteger, nullable=True)
    backend_pid = Column(Integer, nullable=True)
    backend_start = Column(TIMESTAMP(timezone=True), nullable=True)
    backend_application_name = Column(String(64), nullable=True)
    cancel_requested_at = Column(TIMESTAMP(timezone=True), nullable=True)
    finished_at = Column(TIMESTAMP(timezone=True), nullable=True)
    terminal_reason = Column(String(40), nullable=True)
    payload = Column(JSONB(none_as_null=True), nullable=True)
    payload_bytes = Column(Integer, nullable=True)
    exit_confirmed_at = Column(TIMESTAMP(timezone=True), nullable=True)
    released_at = Column(TIMESTAMP(timezone=True), nullable=True)


class ResponseJobBatch(Base):
    """Immutable record of one all-or-nothing explicit recompute admission.

    Attributes:
        id: Batch identity named by the reference-only 202 receipt.
        workspace_id: Workspace of the experiment.
        experiment_id: Study whose responses were requested.
        receipt_id: Command receipt committed with the batch.
        run_ids: Ordered unique selected run identities.
        spec_version_ids: Ordered unique selected active spec version identities.
        job_count: Number of jobs, one per run/version pair.
        expected_record_revision: Experiment record revision the requester named.
        expected_context_revision: Experiment context revision at admission.
        principal_id: Requesting principal.
        actor_name: Requesting display name.
        created_at: Admission time.
    """

    __tablename__ = "response_job_batches"
    __table_args__ = (
        UniqueConstraint(
            "id", "experiment_id", "workspace_id",
            name="uq_response_job_batches_id_experiment_workspace",
        ),
        CheckConstraint(
            "cardinality(run_ids) BETWEEN 1 AND 512 "
            "AND cardinality(spec_version_ids) BETWEEN 1 AND 12 "
            "AND job_count = cardinality(run_ids) * cardinality(spec_version_ids) "
            "AND job_count <= 6144",
            name="chk_response_job_batches_selection",
        ),
        CheckConstraint(
            "expected_record_revision >= 0 AND expected_context_revision >= 0",
            name="chk_response_job_batches_revisions",
        ),
        ForeignKeyConstraint(
            ["experiment_id", "workspace_id"],
            ["experiments.id", "experiments.workspace_id"],
            name="response_job_batches_experiment_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["receipt_id", "experiment_id", "workspace_id"],
            [
                "command_receipt_experiments.receipt_id",
                "command_receipt_experiments.experiment_id",
                "command_receipt_experiments.workspace_id",
            ],
            name="response_job_batches_receipt_id_fkey",
            deferrable=True,
            initially="DEFERRED",
        ),
        Index("idx_response_job_batches_experiment_created", "experiment_id", "created_at"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    experiment_id = Column(UUID(as_uuid=True), nullable=False)
    receipt_id = Column(UUID(as_uuid=True), nullable=False)
    run_ids = Column(ARRAY(UUID(as_uuid=True)), nullable=False)
    spec_version_ids = Column(ARRAY(UUID(as_uuid=True)), nullable=False)
    job_count = Column(Integer, nullable=False)
    expected_record_revision = Column(BigInteger, nullable=False)
    expected_context_revision = Column(BigInteger, nullable=False)
    principal_id = Column(UUID(as_uuid=True), nullable=False)
    actor_name = Column(String(255), nullable=False)
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class ResponseJob(Base):
    """One explicit scalar computation of one response version for one run.

    Request identity, pinned method implementation, plan registration and initiating
    authority are immutable; a database trigger allows only state, failure, result and
    cancellation fields to change and advances ``control_revision`` once per such
    change. Attempt heartbeats live on ``ResponseJobAttempt`` and never touch it.

    Attributes:
        id: Job identity.
        workspace_id: Workspace of the experiment.
        experiment_id: Study whose response is computed.
        batch_id: Admission batch the job belongs to.
        run_id: Selected run.
        response_id: Stable response identity.
        spec_version_id: Immutable spec version computed.
        request_hash: SHA-256 of the canonical run/version/plan/method request.
        method: Method name pinned at admission.
        implementation_digest: Evaluator implementation identity pinned at admission.
        plan_registration_id: Active pilot plan registration at admission.
        plan_digest: Digest of that plan.
        principal_id: Server-derived initiating identity.
        principal_type: Human or service identity discriminator.
        actor_name: Initiating display name.
        credential_kind: Session, API key, or registered development authentication.
        session_id: Session family to recheck, when session-authenticated.
        credential_expires_at: Signed access expiration, rechecked before publication.
        api_key_fingerprint: SHA-256 of the verifier, never the verifier itself.
        state: ``ResponseJobState``.
        failure_code: Closed safe reason when failed.
        failure_detail: Bounded originating refusal and its figures, for an operator.
        attempt_count: Attempts claimed so far, at most three.
        analysis_run_id: Immutable scientific execution on success.
        analysis_result_id: Its single result on success.
        control_revision: Public counter advanced once per state change.
        cancel_requested_at: When cancellation was requested, if ever.
        created_at: Admission time.
        finished_at: Terminal time.
    """

    __tablename__ = "response_jobs"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_response_jobs_id_workspace"),
        UniqueConstraint("batch_id", "run_id", "spec_version_id", name="uq_response_jobs_pair"),
        CheckConstraint(
            vocabulary_check("state", ResponseJobState), name="chk_response_jobs_state"
        ),
        CheckConstraint(
            "(state IN ('succeeded','failed','cancelled')) = (finished_at IS NOT NULL) "
            "AND (state = 'succeeded') = (analysis_run_id IS NOT NULL) "
            "AND (analysis_run_id IS NULL) = (analysis_result_id IS NULL) "
            "AND (state = 'failed') = (failure_code IS NOT NULL) "
            "AND (state <> 'cancelled' OR cancel_requested_at IS NOT NULL)",
            name="chk_response_jobs_outcome",
        ),
        CheckConstraint(
            "failure_detail IS NULL OR (failure_code IS NOT NULL "
            "AND jsonb_typeof(failure_detail) = 'object' "
            "AND octet_length(failure_detail::text) <= 4096)",
            name="chk_response_jobs_failure_detail",
        ),
        CheckConstraint(
            "attempt_count BETWEEN 0 AND 3 AND control_revision >= 0 "
            "AND (state <> 'running' OR attempt_count > 0)",
            name="chk_response_jobs_counters",
        ),
        CheckConstraint(
            "request_hash ~ '^[0-9a-f]{64}$' AND implementation_digest ~ '^[0-9a-f]{64}$' "
            "AND plan_digest ~ '^[0-9a-f]{64}$'",
            name="chk_response_jobs_digests",
        ),
        CheckConstraint(
            "principal_type IN ('user','service')", name="chk_response_jobs_principal"
        ),
        CheckConstraint(INITIATING_AUTHORITY_CHECK, name="chk_response_jobs_authority"),
        ForeignKeyConstraint(
            ["experiment_id", "workspace_id"],
            ["experiments.id", "experiments.workspace_id"],
            name="response_jobs_experiment_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["batch_id", "experiment_id", "workspace_id"],
            [
                "response_job_batches.id",
                "response_job_batches.experiment_id",
                "response_job_batches.workspace_id",
            ],
            name="response_jobs_batch_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="response_jobs_run_id_fkey",
            ondelete="NO ACTION",
        ),
        ForeignKeyConstraint(
            ["spec_version_id", "response_id", "experiment_id", "workspace_id"],
            [
                "experiment_response_spec_versions.id",
                "experiment_response_spec_versions.response_id",
                "experiment_response_spec_versions.experiment_id",
                "experiment_response_spec_versions.workspace_id",
            ],
            name="response_jobs_spec_version_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["plan_registration_id"],
            ["pilot_catalogue_registrations.id"],
            name="response_jobs_plan_registration_id_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["analysis_run_id", "workspace_id"],
            ["analysis_runs.id", "analysis_runs.workspace_id"],
            name="response_jobs_analysis_run_id_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["analysis_result_id", "analysis_run_id"],
            ["analysis_results.id", "analysis_results.analysis_run_id"],
            name="response_jobs_analysis_result_id_fkey",
            ondelete="RESTRICT",
        ),
        Index("idx_response_jobs_workspace_state", "workspace_id", "state", "created_at"),
        Index("idx_response_jobs_experiment_created", "experiment_id", "created_at"),
        Index("idx_response_jobs_batch", "batch_id"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    experiment_id = Column(UUID(as_uuid=True), nullable=False)
    batch_id = Column(UUID(as_uuid=True), nullable=False)
    run_id = Column(UUID(as_uuid=True), nullable=False)
    response_id = Column(UUID(as_uuid=True), nullable=False)
    spec_version_id = Column(UUID(as_uuid=True), nullable=False)
    request_hash = Column(String(64), nullable=False)
    method = Column(String(30), nullable=False)
    implementation_digest = Column(String(64), nullable=False)
    plan_registration_id = Column(UUID(as_uuid=True), nullable=False)
    plan_digest = Column(String(64), nullable=False)
    principal_id = Column(UUID(as_uuid=True), nullable=False)
    principal_type = Column(String(10), nullable=False)
    actor_name = Column(String(255), nullable=False)
    credential_kind = Column(String(12), nullable=False)
    session_id = Column(UUID(as_uuid=True), nullable=True)
    credential_expires_at = Column(TIMESTAMP(timezone=True), nullable=True)
    api_key_fingerprint = Column(String(64), nullable=True)
    state = Column(String(12), nullable=False, server_default=ResponseJobState.QUEUED.value)
    failure_code = Column(String(40), nullable=True)
    failure_detail = Column(JSONB, nullable=True)
    attempt_count = Column(Integer, nullable=False, server_default=text("0"))
    analysis_run_id = Column(UUID(as_uuid=True), nullable=True)
    analysis_result_id = Column(UUID(as_uuid=True), nullable=True)
    control_revision = Column(BigInteger, nullable=False, server_default=text("0"))
    cancel_requested_at = Column(TIMESTAMP(timezone=True), nullable=True)
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    finished_at = Column(TIMESTAMP(timezone=True), nullable=True)


class ResponseJobAttempt(Base):
    """One fenced claim of a response job by one supervisor process.

    Identity, token, host identity and the original absolute deadlines are immutable.
    The attempt occupies a workspace execution slot until ``released_at`` is set, which
    happens only after publication or a verified child exit; clearing the registered
    database backend is not exit evidence.

    Attributes:
        id: Attempt identity.
        workspace_id: Workspace whose slot the attempt occupies.
        job_id: Claimed job.
        attempt_number: Claim ordinal within the job, from 1.
        token: Fence token a stale attempt can never match.
        service_instance_id: Supervisor service instance that claimed the job.
        host_boot_id: Kernel boot identity of the claiming host.
        pid_namespace_inode: PID namespace of the claiming service.
        supervisor_pid: Claiming supervisor process.
        supervisor_start_ticks: Kernel start ticks of that supervisor, proving PID identity.
        child_pid: Contained child process, once started.
        child_start_ticks: Kernel start ticks of that child, proving PID identity.
        claimed_at: Claim time.
        sql_deadline_at: Absolute extraction deadline, never renewed.
        wall_deadline_at: Absolute wall deadline, never renewed.
        lease_expires_at: Renewable heartbeat lease expiry.
        heartbeat_at: Last heartbeat.
        cancel_requested_at: When cancellation reached this attempt.
        backend_pid: Registered scientific database backend, while a snapshot is open.
        backend_start: Start time of that backend.
        backend_application_name: Application name that backend carries.
        finished_at: When the attempt stopped doing work.
        terminal_reason: Closed reason the attempt ended.
        exit_confirmed_at: When the child's exit was verified through its pidfd.
        released_at: When the slot was released.
    """

    __tablename__ = "response_job_attempts"
    __table_args__ = (
        UniqueConstraint("token", name="uq_response_job_attempts_token"),
        UniqueConstraint("job_id", "attempt_number", name="uq_response_job_attempts_number"),
        CheckConstraint(
            "attempt_number BETWEEN 1 AND 3", name="chk_response_job_attempts_number"
        ),
        CheckConstraint(
            "claimed_at < sql_deadline_at AND sql_deadline_at <= wall_deadline_at "
            "AND lease_expires_at > claimed_at AND heartbeat_at >= claimed_at",
            name="chk_response_job_attempts_deadlines",
        ),
        CheckConstraint(
            "(child_pid IS NULL) = (child_start_ticks IS NULL) "
            "AND (child_pid IS NULL OR child_pid > 0) AND supervisor_pid > 0 "
            "AND supervisor_start_ticks >= 0 AND pid_namespace_inode > 0",
            name="chk_response_job_attempts_process",
        ),
        CheckConstraint(
            "(backend_pid IS NULL) = (backend_start IS NULL) "
            "AND (backend_pid IS NULL) = (backend_application_name IS NULL)",
            name="chk_response_job_attempts_backend",
        ),
        CheckConstraint(
            "(finished_at IS NULL) = (terminal_reason IS NULL) "
            "AND (released_at IS NULL OR (finished_at IS NOT NULL "
            "AND exit_confirmed_at IS NOT NULL AND backend_pid IS NULL)) "
            "AND (exit_confirmed_at IS NULL OR finished_at IS NOT NULL)",
            name="chk_response_job_attempts_terminal",
        ),
        ForeignKeyConstraint(
            ["job_id", "workspace_id"],
            ["response_jobs.id", "response_jobs.workspace_id"],
            name="response_job_attempts_job_id_fkey",
            ondelete="CASCADE",
        ),
        Index(
            "uq_response_job_attempts_unreleased",
            "job_id",
            unique=True,
            postgresql_where=text("released_at IS NULL"),
        ),
        Index(
            "idx_response_job_attempts_workspace_unreleased",
            "workspace_id",
            postgresql_where=text("released_at IS NULL"),
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    job_id = Column(UUID(as_uuid=True), nullable=False)
    attempt_number = Column(Integer, nullable=False)
    token = Column(UUID(as_uuid=True), nullable=False)
    service_instance_id = Column(UUID(as_uuid=True), nullable=False)
    host_boot_id = Column(UUID(as_uuid=True), nullable=False)
    pid_namespace_inode = Column(BigInteger, nullable=False)
    supervisor_pid = Column(Integer, nullable=False)
    supervisor_start_ticks = Column(BigInteger, nullable=False)
    child_pid = Column(Integer, nullable=True)
    child_start_ticks = Column(BigInteger, nullable=True)
    claimed_at = Column(TIMESTAMP(timezone=True), nullable=False)
    sql_deadline_at = Column(TIMESTAMP(timezone=True), nullable=False)
    wall_deadline_at = Column(TIMESTAMP(timezone=True), nullable=False)
    lease_expires_at = Column(TIMESTAMP(timezone=True), nullable=False)
    heartbeat_at = Column(TIMESTAMP(timezone=True), nullable=False)
    cancel_requested_at = Column(TIMESTAMP(timezone=True), nullable=True)
    backend_pid = Column(Integer, nullable=True)
    backend_start = Column(TIMESTAMP(timezone=True), nullable=True)
    backend_application_name = Column(String(64), nullable=True)
    finished_at = Column(TIMESTAMP(timezone=True), nullable=True)
    terminal_reason = Column(String(40), nullable=True)
    exit_confirmed_at = Column(TIMESTAMP(timezone=True), nullable=True)
    released_at = Column(TIMESTAMP(timezone=True), nullable=True)


class ExperimentResponseResult(Base):
    """Current prepared pointer for one response and run; never the only copy of history.

    The pointer names immutable execution, result and manifest rows and freezes the
    identities freshness is compared against. A database trigger lets it advance only to
    a newer or equal spec version, run revision and catalogue epoch.

    Attributes:
        id: Pointer identity.
        workspace_id: Workspace of the experiment.
        experiment_id: Study the response belongs to.
        response_id: Stable response identity.
        run_id: Run the scalar describes; kept after a move as old evidence.
        spec_version_id: Spec version the execution used.
        spec_version: Version number frozen for monotone comparison.
        analysis_run_id: Immutable scientific execution.
        analysis_result_id: Its single result.
        input_manifest_id: Retained input manifest of that execution.
        job_id: Job that published the pointer.
        method: Method name frozen at publication.
        implementation_digest: Evaluator implementation frozen at publication.
        run_data_revision: Run scientific revision frozen at publication.
        catalogue_epoch: Catalogue epoch frozen at publication.
        plan_registration_id: Active plan registration at publication.
        plan_digest: Digest of that plan.
        published_at: Publication time.
    """

    __tablename__ = "experiment_response_results"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id", "response_id", "run_id", name="uq_experiment_response_results_pointer"
        ),
        CheckConstraint(
            "spec_version > 0 AND run_data_revision >= 0 AND catalogue_epoch >= 0",
            name="chk_experiment_response_results_counters",
        ),
        CheckConstraint(
            "implementation_digest ~ '^[0-9a-f]{64}$' AND plan_digest ~ '^[0-9a-f]{64}$'",
            name="chk_experiment_response_results_digests",
        ),
        ForeignKeyConstraint(
            ["experiment_id", "workspace_id"],
            ["experiments.id", "experiments.workspace_id"],
            name="experiment_response_results_experiment_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="experiment_response_results_run_id_fkey",
            ondelete="NO ACTION",
        ),
        ForeignKeyConstraint(
            ["spec_version_id", "response_id", "experiment_id", "workspace_id"],
            [
                "experiment_response_spec_versions.id",
                "experiment_response_spec_versions.response_id",
                "experiment_response_spec_versions.experiment_id",
                "experiment_response_spec_versions.workspace_id",
            ],
            name="experiment_response_results_spec_version_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["analysis_run_id", "workspace_id"],
            ["analysis_runs.id", "analysis_runs.workspace_id"],
            name="experiment_response_results_analysis_run_id_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["analysis_result_id", "analysis_run_id"],
            ["analysis_results.id", "analysis_results.analysis_run_id"],
            name="experiment_response_results_analysis_result_id_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["analysis_run_id", "input_manifest_id"],
            ["analysis_runs.id", "analysis_runs.input_manifest_id"],
            name="experiment_response_results_input_manifest_id_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["job_id", "workspace_id"],
            ["response_jobs.id", "response_jobs.workspace_id"],
            name="experiment_response_results_job_id_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["plan_registration_id"],
            ["pilot_catalogue_registrations.id"],
            name="experiment_response_results_plan_registration_id_fkey",
            ondelete="RESTRICT",
        ),
        Index("idx_experiment_response_results_experiment", "experiment_id", "response_id"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    experiment_id = Column(UUID(as_uuid=True), nullable=False)
    response_id = Column(UUID(as_uuid=True), nullable=False)
    run_id = Column(UUID(as_uuid=True), nullable=False)
    spec_version_id = Column(UUID(as_uuid=True), nullable=False)
    spec_version = Column(Integer, nullable=False)
    analysis_run_id = Column(UUID(as_uuid=True), nullable=False)
    analysis_result_id = Column(UUID(as_uuid=True), nullable=False)
    input_manifest_id = Column(UUID(as_uuid=True), nullable=False)
    job_id = Column(UUID(as_uuid=True), nullable=False)
    method = Column(String(30), nullable=False)
    implementation_digest = Column(String(64), nullable=False)
    run_data_revision = Column(BigInteger, nullable=False)
    catalogue_epoch = Column(BigInteger, nullable=False)
    plan_registration_id = Column(UUID(as_uuid=True), nullable=False)
    plan_digest = Column(String(64), nullable=False)
    published_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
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

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    run_id = Column(UUID(as_uuid=True), ForeignKey("runs.id", ondelete="CASCADE"), nullable=False)
    event_type = Column(String(50), nullable=False)
    event_ts_utc = Column(TIMESTAMP(timezone=True), nullable=True)
    event_ts_raw = Column(String(100), nullable=True)
    time_source = Column(String(20), nullable=False, server_default="export")
    timezone = Column(String(64), nullable=True)
    description = Column(Text, nullable=True)
    event_metadata = Column("metadata", JSONB, nullable=True)
    created_at = Column(
        "created_at",
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    created_by = Column(String(255), nullable=True)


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

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    run_id = Column(UUID(as_uuid=True), ForeignKey("runs.id", ondelete="CASCADE"), nullable=False)
    phase_type = Column(String(50), nullable=False)
    start_event_id = Column(UUID(as_uuid=True), ForeignKey("run_events.id"), nullable=True)
    end_event_id = Column(UUID(as_uuid=True), ForeignKey("run_events.id"), nullable=True)
    start_ts_utc = Column(TIMESTAMP(timezone=True), nullable=True)
    end_ts_utc = Column(TIMESTAMP(timezone=True), nullable=True)
    start_time_hours = Column(Float, nullable=True)
    end_time_hours = Column(Float, nullable=True)
    description = Column(Text, nullable=True)
    phase_metadata = Column("metadata", JSONB, nullable=True)
    created_at = Column(
        "created_at",
        TIMESTAMP(timezone=False),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at = Column(
        "updated_at",
        TIMESTAMP(timezone=False),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
        onupdate=text("CURRENT_TIMESTAMP"),
    )


class DataSourceKind(StrEnum):
    """Which pipeline owns a data source's rows; set at creation and never changed (#644)."""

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

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    run_id = Column(UUID(as_uuid=True), nullable=False)
    uploaded_file_id = Column(
        UUID(as_uuid=True),
        nullable=True,
    )
    source_type = Column(String(50), nullable=False)
    source_kind = Column(
        Text,
        nullable=False,
        server_default=text(f"'{DataSourceKind.TIMESERIES}'"),
    )
    interpretation_timezone = Column(String(64), nullable=True)
    timestamp_policy = Column(
        String(64),
        nullable=False,
        server_default=text("'strict_iso8601_v1'"),
    )
    parser_version = Column(
        String(64),
        nullable=False,
        server_default=text("'fermplot_csv_v2'"),
    )
    interpretation_fingerprint = Column(
        String(64),
        Computed(
            "encode(digest("
            "source_kind || chr(31) || "
            "COALESCE(interpretation_timezone, '') || chr(31) || "
            "timestamp_policy || chr(31) || parser_version, "
            "'sha256'), 'hex')",
            persisted=True,
        ),
        nullable=False,
    )
    origin_provenance = Column(String(32), nullable=True)
    source_name = Column(String(255), nullable=True)
    checksum = Column(String(64), nullable=True)
    ingested_at = Column(TIMESTAMP(timezone=True), nullable=True)
    source_metadata = Column("metadata", JSONB, nullable=True)
    created_at = Column(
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
        placement: Plate coordinate of this acquisition, when it sat in a well.
        acquired_ts_utc: Instant the source declares this stream was read, when it does.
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
        CheckConstraint(
            "placement IS NULL OR ("
            "jsonb_typeof(placement) = 'object' "
            "AND placement->'schema_version' = '1'::jsonb "
            "AND jsonb_typeof(placement->'plate_key') = 'string' "
            "AND jsonb_typeof(placement->'well') = 'string' "
            "AND placement->>'kind' IN ('assay_well', 'culture_well') "
            "AND length(placement->>'plate_key') BETWEEN 1 AND 120 "
            "AND placement->>'well' ~ '^[A-P](0[1-9]|1[0-9]|2[0-4])$') IS TRUE",
            name="chk_acquisitions_placement",
        ),
        CheckConstraint(
            "placement IS NULL "
            "OR (placement->>'kind' = 'assay_well') = (technical_replicate_label IS NOT NULL)",
            name="chk_acquisitions_placement_replicate",
        ),
        Index("idx_acquisitions_workspace_run", "workspace_id", "run_id"),
        Index(
            "uq_acquisitions_placed_well",
            "run_id",
            text("(placement->>'plate_key')"),
            text("(placement->>'well')"),
            text("coalesce(technical_replicate_label, '')"),
            unique=True,
            postgresql_where=text("placement IS NOT NULL"),
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    run_id = Column(UUID(as_uuid=True), nullable=False)
    source_kind = Column(String(20), nullable=False)
    native_origin = Column(JSONB, nullable=False)
    identity_status = Column(String(20), nullable=False)
    instrument_label = Column(String(255), nullable=True)
    channel_label = Column(String(255), nullable=True)
    technical_replicate_label = Column(String(255), nullable=True)
    placement = Column(JSONB(none_as_null=True), nullable=True)
    acquired_ts_utc = Column(TIMESTAMP(timezone=True), nullable=True)
    created_at = Column(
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
            "data_source_id", "channel_kind", "channel_key",
            name="uq_acquisition_segments_source_channel",
        ),
        UniqueConstraint("id", "acquisition_id", name="uq_acquisition_segments_id_acquisition"),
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
            "uq_acquisition_segments_new_channel", "acquisition_id", unique=True,
            postgresql_where=text("mapping_policy = 'new_channel'"),
        ),
        Index("idx_acquisition_segments_workspace_run", "workspace_id", "run_id"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    run_id = Column(UUID(as_uuid=True), nullable=False)
    acquisition_id = Column(UUID(as_uuid=True), nullable=False)
    data_source_id = Column(UUID(as_uuid=True), nullable=False)
    channel_key = Column(String(255), nullable=False)
    channel_kind = Column(String(20), nullable=False)
    mapping_policy = Column(String(20), nullable=False)
    segment_metadata = Column(JSONB, nullable=False)
    created_at = Column(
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
            "status IN ('pending', 'running', 'completed', 'failed', 'superseded',"
            " 'dead_letter')",
            name="chk_ingestion_jobs_status",
        ),
        CheckConstraint(
            "(lease_owner IS NULL) = (lease_token IS NULL)"
            " AND (lease_owner IS NULL) = (lease_expires_at IS NULL)"
            " AND (lease_owner IS NULL) = (heartbeat_at IS NULL)",
            name="chk_ingestion_jobs_lease_fields_together",
        ),
        CheckConstraint(
            "status NOT IN ('completed', 'failed', 'dead_letter')"
            " OR completed_at IS NOT NULL",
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

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    data_source_id = Column(
        UUID(as_uuid=True),
        ForeignKey("data_sources.id", ondelete="CASCADE"),
        nullable=False,
    )
    status = Column(String(20), nullable=False, server_default="pending")
    current_step = Column(String(20), nullable=True)
    step_details = Column(JSONB(none_as_null=True), nullable=True)
    error_message = Column(Text, nullable=True)
    error_detail = Column(JSONB(none_as_null=True), nullable=True)
    job_attempt = Column(Integer, nullable=False, server_default="0")
    lease_owner = Column(String(255), nullable=True)
    lease_token = Column(UUID(as_uuid=True), nullable=True)
    claimed_at = Column(TIMESTAMP(timezone=True), nullable=True)
    lease_expires_at = Column(TIMESTAMP(timezone=True), nullable=True)
    heartbeat_at = Column(TIMESTAMP(timezone=True), nullable=True)
    available_at = Column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    max_attempts = Column(Integer, nullable=False, server_default="5")
    terminal_failure = Column(Boolean, nullable=False, server_default="false")
    failure_kind = Column(String(30), nullable=True)
    last_error_at = Column(TIMESTAMP(timezone=True), nullable=True)
    last_error_type = Column(String(100), nullable=True)
    last_error_message = Column(Text, nullable=True)
    started_at = Column(TIMESTAMP(timezone=True), nullable=True)
    completed_at = Column(TIMESTAMP(timezone=True), nullable=True)
    actor = Column(String(255), nullable=True)
    created_at = Column(
        "created_at",
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at = Column(
        "updated_at",
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
        onupdate=text("CURRENT_TIMESTAMP"),
    )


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
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    data_source_id = Column(
        UUID(as_uuid=True),
        ForeignKey("data_sources.id", ondelete="CASCADE"),
        nullable=False,
    )
    column_name = Column(String(255), nullable=False)
    measurement_type_id = Column(
        UUID(as_uuid=True),
        ForeignKey("measurement_types.id"),
        nullable=True,
    )
    unit_id = Column(UUID(as_uuid=True), ForeignKey("units.id"), nullable=True)
    unit_resolution = Column(
        String(20),
        nullable=False,
        default=UnitResolutionState.ABSENT.value,
        server_default="absent",
    )
    unit_symbol_raw = Column(String(50), nullable=True)
    resolution_method = Column(String(20), nullable=False)
    confidence = Column(Float, nullable=False, server_default="0")
    candidates_json = Column(JSONB, nullable=True)
    is_confirmed = Column(Boolean, nullable=False, server_default="false")
    created_at = Column(
        "created_at",
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at = Column(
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
        value_numeric: Parsed numeric value.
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

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    job_id = Column(
        UUID(as_uuid=True),
        ForeignKey("ingestion_jobs.id", ondelete="CASCADE"),
        nullable=False,
    )
    data_source_id = Column(
        UUID(as_uuid=True),
        ForeignKey("data_sources.id", ondelete="CASCADE"),
        nullable=False,
    )
    row_index = Column(Integer, nullable=False)
    acquisition_id = Column(UUID(as_uuid=True), ForeignKey("acquisitions.id"), nullable=True)
    acquisition_source_segment_id = Column(UUID(as_uuid=True), nullable=True)
    column_name = Column(String(255), nullable=False)
    time_raw = Column(String(100), nullable=True)
    time_hours = Column(Float, nullable=True)
    ts_utc = Column(TIMESTAMP(timezone=True), nullable=True)
    value_raw = Column(String(500), nullable=True)
    value_numeric = Column(Float, nullable=True)
    unit_raw = Column(String(50), nullable=True)
    raw_metadata = Column(JSONB, nullable=True)
    created_at = Column(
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

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    raw_measurement_id = Column(
        UUID(as_uuid=True),
        ForeignKey("measurements_raw.id", ondelete="CASCADE"),
        nullable=False,
    )
    acquisition_id = Column(UUID(as_uuid=True), ForeignKey("acquisitions.id"), nullable=True)
    acquisition_source_segment_id = Column(UUID(as_uuid=True), nullable=True)
    job_id = Column(
        UUID(as_uuid=True),
        ForeignKey("ingestion_jobs.id", ondelete="CASCADE"),
        nullable=False,
    )
    data_source_id = Column(
        UUID(as_uuid=True),
        ForeignKey("data_sources.id", ondelete="CASCADE"),
        nullable=False,
    )
    measurement_type_id = Column(
        UUID(as_uuid=True),
        ForeignKey("measurement_types.id"),
        nullable=False,
    )
    measurement_type_version = Column(Integer, nullable=True)
    metric_mapping_id = Column(
        UUID(as_uuid=True),
        ForeignKey("metric_mappings.id", ondelete="SET NULL"),
        nullable=True,
    )
    time_hours = Column(Float, nullable=False)
    ts_utc = Column(TIMESTAMP(timezone=True), nullable=True)
    ts_raw = Column(String(100), nullable=True)
    time_source = Column(String(20), nullable=False, server_default="export")
    timezone = Column(String(64), nullable=True)
    unit_id = Column(UUID(as_uuid=True), ForeignKey("units.id"), nullable=True)
    unit_resolution = Column(
        String(20),
        nullable=False,
        default=UnitResolutionState.ABSENT.value,
        server_default="absent",
    )
    original_unit_id = Column(
        UUID(as_uuid=True),
        ForeignKey("units.id", name="fk_measurements_normalized_original_unit_id_units"),
        nullable=True,
    )
    value_numeric = Column(Float, nullable=True)
    original_value = Column(Float, nullable=True)
    value_text = Column(Text, nullable=True)
    quality = Column(String(20), nullable=False, server_default="good")
    validation_flags = Column(JSONB, nullable=True)
    norm_metadata = Column(JSONB, nullable=True)
    created_at = Column(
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
        UniqueConstraint("id", "run_id", name="uq_samples_id_run"),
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

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    run_id = Column(UUID(as_uuid=True), ForeignKey("runs.id", ondelete="CASCADE"), nullable=False)
    data_source_id = Column(
        UUID(as_uuid=True), ForeignKey("data_sources.id", ondelete="SET NULL"), nullable=True
    )
    ingestion_job_id = Column(
        UUID(as_uuid=True),
        ForeignKey("ingestion_jobs.id", ondelete="SET NULL"),
        nullable=True,
    )
    sample_code = Column(String(100), nullable=False)
    sample_name = Column(String(255), nullable=True)
    sample_time_hours = Column(Float, nullable=True)
    sample_ts_utc = Column(TIMESTAMP(timezone=True), nullable=True)
    sample_ts_raw = Column(String(100), nullable=True)
    timezone = Column(String(64), nullable=True)
    time_source = Column(String(20), nullable=False, server_default="manual")
    source_type = Column(String(50), nullable=True)
    run_event_id = Column(
        UUID(as_uuid=True), ForeignKey("run_events.id", ondelete="SET NULL"), nullable=True
    )
    phase_label = Column(String(100), nullable=True)
    sample_metadata = Column("metadata", JSONB, nullable=True)
    created_at = Column(
        "created_at",
        TIMESTAMP(timezone=False),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at = Column(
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

    sample_id = Column(
        UUID(as_uuid=True), ForeignKey("samples.id", ondelete="CASCADE"), primary_key=True
    )
    ingestion_job_id = Column(
        UUID(as_uuid=True), ForeignKey("ingestion_jobs.id", ondelete="CASCADE"), primary_key=True
    )
    data_source_id = Column(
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

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    sample_id = Column(
        UUID(as_uuid=True), ForeignKey("samples.id", ondelete="CASCADE"), nullable=False
    )
    acquisition_id = Column(UUID(as_uuid=True), ForeignKey("acquisitions.id"), nullable=True)
    acquisition_source_segment_id = Column(UUID(as_uuid=True), nullable=True)
    observation_origin = Column(JSONB, nullable=True)
    run_id = Column(UUID(as_uuid=True), ForeignKey("runs.id", ondelete="CASCADE"), nullable=False)
    data_source_id = Column(
        UUID(as_uuid=True), ForeignKey("data_sources.id", ondelete="SET NULL"), nullable=True
    )
    ingestion_job_id = Column(
        UUID(as_uuid=True),
        ForeignKey("ingestion_jobs.id", ondelete="SET NULL"),
        nullable=True,
    )
    measurement_type_id = Column(
        UUID(as_uuid=True), ForeignKey("measurement_types.id"), nullable=False
    )
    measurement_type_version = Column(Integer, nullable=True)
    unit_id = Column(UUID(as_uuid=True), ForeignKey("units.id"), nullable=True)
    canonical_unit_id = Column(
        UUID(as_uuid=True),
        ForeignKey("units.id", name="fk_assay_results_canonical_unit_id_units"),
        nullable=True,
    )
    measurement_id = Column(
        UUID(as_uuid=True), ForeignKey("measurements.id", ondelete="SET NULL"), nullable=True
    )
    value_numeric = Column(Float, nullable=True)
    canonical_value_numeric = Column(Float, nullable=True)
    value_text = Column(Text, nullable=True)
    value_json = Column(JSONB, nullable=True)
    method = Column(String(100), nullable=True)
    preparation = Column(Text, nullable=True)
    dilution_factor = Column(Float, nullable=True)
    quality = Column(String(20), nullable=False, server_default="good")
    validation_flags = Column(JSONB, nullable=True)
    result_metadata = Column("metadata", JSONB, nullable=True)
    created_at = Column(
        "created_at",
        TIMESTAMP(timezone=False),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at = Column(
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
            "status IN ('pending','running','completed','failed')",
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

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    corpus_name = Column(String(255), nullable=False)
    corpus_fingerprint = Column(String(64), nullable=False)
    manifest_schema_version = Column(Integer, nullable=False)
    generator_revision = Column(String(100), nullable=False)
    expected_run_count = Column(Integer, nullable=False)
    expected_measurement_count = Column(BigInteger, nullable=True)
    actor_label = Column(String(255), nullable=False)
    status = Column(String(20), nullable=False, server_default="pending")
    created_count = Column(Integer, nullable=False, server_default="0")
    adopted_count = Column(Integer, nullable=False, server_default="0")
    failed_count = Column(Integer, nullable=False, server_default="0")
    created_at = Column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at = Column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
        onupdate=text("CURRENT_TIMESTAMP"),
    )
    completed_at = Column(TIMESTAMP(timezone=True), nullable=True)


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

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    corpus_load_id = Column(UUID(as_uuid=True), nullable=False)
    corpus_run_key = Column(String(255), nullable=False)
    entry_fingerprint = Column(String(64), nullable=False)
    csv_sha256 = Column(String(64), nullable=False)
    truth_sha256 = Column(String(64), nullable=True)
    status = Column(String(20), nullable=False, server_default="pending")
    disposition = Column(String(20), nullable=True)
    run_id = Column(UUID(as_uuid=True), nullable=True)
    attempt_count = Column(Integer, nullable=False, server_default="0")
    error_message = Column(Text, nullable=True)
    started_at = Column(TIMESTAMP(timezone=True), nullable=True)
    completed_at = Column(TIMESTAMP(timezone=True), nullable=True)
    created_at = Column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at = Column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
        onupdate=text("CURRENT_TIMESTAMP"),
    )


class RetainedStorageCapacity(Base):
    """Measured free-space floor protecting every writer on the retained volume.

    Attributes:
        id: Singleton control identity.
        volume_device: Device identity of the measured storage root.
        minimum_free_bytes: Space reserved for database, backups and operation.
        reserved_bytes: Outstanding bytes not yet durably charged to physical storage.
        measurement_digest: Digest of the operator's retained capacity measurement.
        configured_at: Time of explicit capacity configuration.
    """

    __tablename__ = "retained_storage_capacity"
    __table_args__ = (
        CheckConstraint("id = 1", name="chk_retained_capacity_singleton"),
        CheckConstraint(
            "minimum_free_bytes >= 0 AND reserved_bytes >= 0", name="chk_retained_capacity_bytes"
        ),
        CheckConstraint(
            "measurement_digest ~ '^[0-9a-f]{64}$'", name="chk_retained_capacity_measurement"
        ),
    )
    id = Column(SmallInteger, primary_key=True, autoincrement=False)
    volume_device = Column(BigInteger, nullable=False)
    minimum_free_bytes = Column(BigInteger, nullable=False)
    reserved_bytes = Column(BigInteger, nullable=False, server_default=text("0"))
    measurement_digest = Column(String(64), nullable=False)
    configured_at = Column(TIMESTAMP(timezone=True), nullable=False, server_default=text("now()"))


class ScientificStorageBudget(Base):
    """Explicit workspace allowance for immutable scientific input bytes.

    Attributes:
        workspace_id: Workspace owning the configured allowance.
        retained_limit_bytes: Measured maximum for newly retained input chunks.
        accounted_bytes: Registered immutable chunk bytes, including orphans.
        reserved_bytes: Outstanding unpublished input-byte allowance.
        measurement_digest: Digest of the operator's capacity measurement.
        configured_at: Time of explicit allowance configuration.
    """

    __tablename__ = "scientific_storage_budgets"
    __table_args__ = (
        CheckConstraint(
            "retained_limit_bytes > 0 AND accounted_bytes >= 0 AND reserved_bytes >= 0 "
            "AND accounted_bytes + reserved_bytes <= retained_limit_bytes",
            name="chk_scientific_budget_bytes",
        ),
        CheckConstraint(
            "measurement_digest ~ '^[0-9a-f]{64}$'", name="chk_scientific_budget_measurement"
        ),
    )
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), primary_key=True
    )
    retained_limit_bytes = Column(BigInteger, nullable=False)
    accounted_bytes = Column(BigInteger, nullable=False, server_default=text("0"))
    reserved_bytes = Column(BigInteger, nullable=False, server_default=text("0"))
    measurement_digest = Column(String(64), nullable=False)
    configured_at = Column(TIMESTAMP(timezone=True), nullable=False, server_default=text("now()"))


class ScientificStorageReservation(Base):
    """Persistent volume reservation retained across unknown writer failures.

    Attributes:
        id: Server-authored reservation identity.
        workspace_id: Workspace responsible for these bytes.
        request_id: Idempotent admission identity.
        attempt_id: Immutable attempt identity; uploads use the request identity.
        purpose: Upload or scientific input materialization.
        byte_ceiling: Maximum physical bytes this admission permits.
        remaining_bytes: Unwritten or unconfirmed bytes still reserved.
        state: Active, published, or abandoned accounting state.
        created_at: Admission timestamp.
        finished_at: Timestamp of confirmed publication or cleanup.
    """

    __tablename__ = "scientific_storage_reservations"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_scientific_reservation_owner"),
        UniqueConstraint(
            "workspace_id", "request_id", "attempt_id", name="uq_scientific_reservation_request"
        ),
        CheckConstraint(
            "purpose IN ('upload','scalar')", name="chk_scientific_reservation_purpose"
        ),
        CheckConstraint(
            "byte_ceiling > 0 AND byte_ceiling <= 2147483648 AND remaining_bytes >= 0 "
            "AND remaining_bytes <= byte_ceiling",
            name="chk_scientific_reservation_bytes",
        ),
        CheckConstraint(
            "state IN ('active','published','abandoned') "
            "AND ((state = 'active') = (finished_at IS NULL)) "
            "AND (state <> 'published' OR remaining_bytes = 0)",
            name="chk_scientific_reservation_state",
        ),
    )
    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    request_id = Column(UUID(as_uuid=True), nullable=False)
    attempt_id = Column(UUID(as_uuid=True), nullable=False)
    purpose = Column(String(10), nullable=False)
    byte_ceiling = Column(BigInteger, nullable=False)
    remaining_bytes = Column(BigInteger, nullable=False)
    state = Column(String(10), nullable=False, server_default=text("'active'"))
    created_at = Column(TIMESTAMP(timezone=True), nullable=False, server_default=text("now()"))
    finished_at = Column(TIMESTAMP(timezone=True), nullable=True)


class IngestionUploadDestination(Base):
    """Immutable approved empty-slot destination and private initiating authority.

    Queueing retains intent without reserving or binding the slot. A worker must
    revalidate it and publish binding only with the successful scientific transaction.
    The job marker survives a deleted destination, so execution then fails closed.

    Attributes:
        id: Immutable destination marker stored in the worker payload.
        workspace_id: Required workspace owner shared by every referenced row.
        job_id: Exactly one queued ingestion attempt family.
        data_source_id: Source owned by the queued job.
        run_id: New unhomed execution created by this upload.
        experiment_id: Approved destination experiment.
        unit_id: Existing planned slot; no design is created by the upload.
        receipt_id: Retained enqueue command receipt.
        expected_record_revision: Exact destination revision approved by the uploader.
        principal_id: Server-derived initiating identity.
        principal_type: Human or service identity discriminator.
        actor_name: Initiating display name retained for authored history.
        credential_kind: Session, API key, or registered development authentication.
        session_id: Session family to recheck, when session-authenticated.
        credential_expires_at: Signed access expiration, rechecked before publication.
        api_key_fingerprint: SHA-256 of the verifier, never a token or verifier itself.
        created_at: Database queue-intent creation timestamp.
    """

    __tablename__ = "ingestion_upload_destinations"
    __table_args__ = (
        UniqueConstraint("job_id", name="uq_ingestion_upload_destinations_job"),
        CheckConstraint(
            "expected_record_revision >= 0",
            name="chk_ingestion_upload_destinations_revision",
        ),
        CheckConstraint(
            "principal_type IN ('user','service')",
            name="chk_ingestion_upload_destinations_principal",
        ),
        CheckConstraint(
            "(credential_kind = 'session' AND principal_type = 'user' AND session_id IS NOT NULL "
            "AND credential_expires_at IS NOT NULL AND api_key_fingerprint IS NULL) OR "
            "(credential_kind = 'api_key' AND principal_type = 'service' AND session_id IS NULL "
            "AND credential_expires_at IS NULL AND api_key_fingerprint IS NOT NULL "
            "AND api_key_fingerprint ~ '^[0-9a-f]{64}$') OR "
            "(credential_kind = 'development' AND session_id IS NULL "
            "AND credential_expires_at IS NULL AND api_key_fingerprint IS NULL)",
            name="chk_ingestion_upload_destinations_authority",
        ),
        ForeignKeyConstraint(
            ["job_id", "data_source_id"],
            ["ingestion_jobs.id", "ingestion_jobs.data_source_id"],
            name="ingestion_upload_destinations_job_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["data_source_id", "run_id", "workspace_id"],
            ["data_sources.id", "data_sources.run_id", "data_sources.workspace_id"],
            name="ingestion_upload_destinations_source_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["unit_id", "experiment_id", "workspace_id"],
            [
                "experiment_design_units.id",
                "experiment_design_units.experiment_id",
                "experiment_design_units.workspace_id",
            ],
            name="ingestion_upload_destinations_unit_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["receipt_id", "experiment_id", "workspace_id"],
            [
                "command_receipts.id",
                "command_receipts.experiment_id",
                "command_receipts.workspace_id",
            ],
            name="ingestion_upload_destinations_receipt_id_fkey",
            ondelete="CASCADE",
            deferrable=True,
            initially="DEFERRED",
        ),
        Index(
            "idx_ingestion_upload_destinations_workspace",
            "workspace_id",
            "experiment_id",
        ),
    )

    id = Column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id = Column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    job_id = Column(UUID(as_uuid=True), nullable=False)
    data_source_id = Column(UUID(as_uuid=True), nullable=False)
    run_id = Column(UUID(as_uuid=True), nullable=False)
    experiment_id = Column(UUID(as_uuid=True), nullable=False)
    unit_id = Column(UUID(as_uuid=True), nullable=False)
    receipt_id = Column(UUID(as_uuid=True), nullable=False)
    expected_record_revision = Column(BigInteger, nullable=False)
    principal_id = Column(UUID(as_uuid=True), nullable=False)
    principal_type = Column(String(10), nullable=False)
    actor_name = Column(String(255), nullable=False)
    credential_kind = Column(String(12), nullable=False)
    session_id = Column(UUID(as_uuid=True), nullable=True)
    credential_expires_at = Column(TIMESTAMP(timezone=True), nullable=True)
    api_key_fingerprint = Column(String(64), nullable=True)
    created_at = Column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )


class ScientificBlob(Base):
    """Immutable workspace-scoped file ledger charged before manifest publication.

    Attributes:
        id: Server-authored blob identity.
        workspace_id: Workspace owning these bytes.
        sha256: Digest of the complete canonical chunk bytes.
        byte_length: Bounded physical file length.
        storage_key: Relative private content-addressed path.
        format_version: Retained record encoding version.
        creating_reservation_id: Admission charged for the first durable copy.
        created_at: Ledger registration timestamp.
    """

    __tablename__ = "scientific_blobs"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_scientific_blob_owner"),
        UniqueConstraint("workspace_id", "sha256", name="uq_scientific_blob_digest"),
        UniqueConstraint("workspace_id", "storage_key", name="uq_scientific_blob_key"),
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="chk_scientific_blob_digest"),
        CheckConstraint(
            "byte_length > 0 AND byte_length <= 4194304 AND format_version = 1",
            name="chk_scientific_blob_size",
        ),
        ForeignKeyConstraint(
            ["creating_reservation_id", "workspace_id"],
            ["scientific_storage_reservations.id", "scientific_storage_reservations.workspace_id"],
            name="scientific_blob_reservation_fkey",
            ondelete="RESTRICT",
        ),
    )
    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    sha256 = Column(String(64), nullable=False)
    byte_length = Column(BigInteger, nullable=False)
    storage_key = Column(String(512), nullable=False)
    format_version = Column(SmallInteger, nullable=False)
    creating_reservation_id = Column(UUID(as_uuid=True), nullable=False)
    created_at = Column(TIMESTAMP(timezone=True), nullable=False, server_default=text("now()"))


class ScientificInputManifest(Base):
    """Immutable complete input identity for one retained scalar execution.

    Attributes:
        id: Server-authored manifest identity.
        workspace_id: Workspace owning the retained scientific execution.
        run_id: Run whose frozen observations were selected.
        acquisition_id: The resolved acquisition, absent for unresolved selection.
        schema_version: Closed retained manifest schema version.
        root_sha256: Digest of canonical context and ordered file references.
        context: Bounded frozen resolver, method, spec and result context.
        observed_count: Number of retained observation records.
        chunk_count: Exact contiguous chunk relation cardinality.
        chunk_bytes: Total bytes referenced by the ordered chunks.
        source_count: Exact original source file pin cardinality.
        created_at: Manifest publication timestamp.
        publishing_transaction_id: Server-owned transaction identity, including savepoints.
    """

    __tablename__ = "scientific_input_manifests"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_scientific_manifest_owner"),
        CheckConstraint(
            "schema_version = 1 AND root_sha256 ~ '^[0-9a-f]{64}$'",
            name="chk_scientific_manifest_version",
        ),
        CheckConstraint(
            "observed_count BETWEEN 0 AND 25000000 AND chunk_count BETWEEN 0 AND 512 AND "
            "chunk_bytes BETWEEN 0 AND 2147483648 AND source_count BETWEEN 0 AND 1024",
            name="chk_scientific_manifest_limits",
        ),
        CheckConstraint(
            "jsonb_typeof(context) = 'object' AND octet_length(context::text) <= 5242880",
            name="chk_scientific_manifest_context",
        ),
        ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="scientific_manifest_run_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["acquisition_id", "workspace_id", "run_id"],
            ["acquisitions.id", "acquisitions.workspace_id", "acquisitions.run_id"],
            name="scientific_manifest_acquisition_fkey",
            ondelete="RESTRICT",
        ),
    )
    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    run_id = Column(UUID(as_uuid=True), nullable=False)
    acquisition_id = Column(UUID(as_uuid=True), nullable=True)
    schema_version = Column(SmallInteger, nullable=False)
    root_sha256 = Column(String(64), nullable=False)
    context = Column(JSONB, nullable=False)
    publishing_transaction_id = Column(
        BigInteger, nullable=False, server_default=text("txid_current()")
    )
    observed_count = Column(BigInteger, nullable=False)
    chunk_count = Column(Integer, nullable=False)
    chunk_bytes = Column(BigInteger, nullable=False)
    source_count = Column(Integer, nullable=False)
    created_at = Column(TIMESTAMP(timezone=True), nullable=False, server_default=text("now()"))


class ScientificManifestChunk(Base):
    """Ordered immutable chunks belonging to one atomically published manifest.

    Attributes:
        manifest_id: Immutable manifest being assembled in this transaction.
        workspace_id: Shared workspace owner of manifest and blob.
        ordinal: Zero-based contiguous chunk order.
        blob_id: Registered durable blob identity.
        record_count: Number of canonical records in the chunk.
        kind: Observations or consumed provenance records.
        byte_length: Exact byte count matching the blob ledger.
    """

    __tablename__ = "scientific_manifest_chunks"
    __table_args__ = (
        CheckConstraint(
            "ordinal BETWEEN 0 AND 511 AND record_count > 0 AND record_count <= 25000000 AND kind"
            " IN ('observations','provenance') AND byte_length BETWEEN 1 AND 4194304",
            name="chk_scientific_chunk_limits",
        ),
        ForeignKeyConstraint(
            ["manifest_id", "workspace_id"],
            ["scientific_input_manifests.id", "scientific_input_manifests.workspace_id"],
            name="scientific_chunk_manifest_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["blob_id", "workspace_id"],
            ["scientific_blobs.id", "scientific_blobs.workspace_id"],
            name="scientific_chunk_blob_fkey",
            ondelete="RESTRICT",
        ),
    )
    manifest_id = Column(UUID(as_uuid=True), primary_key=True)
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    ordinal = Column(Integer, primary_key=True)
    blob_id = Column(UUID(as_uuid=True), nullable=False)
    record_count = Column(BigInteger, nullable=False)
    kind = Column(String(12), nullable=False)
    byte_length = Column(BigInteger, nullable=False)


class ScientificManifestSource(Base):
    """Original retained source bytes pinned by a published scientific execution.

    Attributes:
        manifest_id: Immutable manifest owning the pin.
        workspace_id: Shared owner of manifest, source and original upload.
        data_source_id: Source whose parser and checksum evidence was consumed.
        uploaded_file_id: Original uploaded artifact that must remain retained.
        original_storage_key: Original persisted upload path protected against mutation.
        storage_key: Portable root-relative path for isolated restoration.
        role: Original upload or explicitly synthetic assay truth evidence.
        sha256: Verified complete original source digest.
        byte_length: Verified original source length.
        provenance_chunk_ordinal: Chunk retaining the consumed source facts.
    """

    __tablename__ = "scientific_manifest_sources"
    __table_args__ = (
        UniqueConstraint("manifest_id", "data_source_id", "role", name="uq_scientific_source_role"),
        CheckConstraint(
            "role IN ('original_upload','synthetic_truth')", name="chk_scientific_source_role"
        ),
        CheckConstraint(
            "sha256 ~ '^[0-9a-f]{64}$' AND byte_length >= 0", name="chk_scientific_source_evidence"
        ),
        ForeignKeyConstraint(
            ["manifest_id", "workspace_id"],
            ["scientific_input_manifests.id", "scientific_input_manifests.workspace_id"],
            name="scientific_source_manifest_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["data_source_id", "workspace_id"],
            ["data_sources.id", "data_sources.workspace_id"],
            name="scientific_source_data_source_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["uploaded_file_id", "workspace_id"],
            ["uploaded_files.id", "uploaded_files.workspace_id"],
            name="scientific_source_upload_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["manifest_id", "provenance_chunk_ordinal"],
            ["scientific_manifest_chunks.manifest_id", "scientific_manifest_chunks.ordinal"],
            name="scientific_source_provenance_fkey",
            ondelete="RESTRICT",
        ),
    )
    manifest_id = Column(UUID(as_uuid=True), primary_key=True)
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    data_source_id = Column(UUID(as_uuid=True), primary_key=True)
    uploaded_file_id = Column(UUID(as_uuid=True), nullable=False)
    original_storage_key = Column(Text, nullable=False)
    storage_key = Column(Text, primary_key=True)
    role = Column(String(20), nullable=False)
    sha256 = Column(String(64), nullable=False)
    byte_length = Column(BigInteger, nullable=False)
    provenance_chunk_ordinal = Column(Integer, nullable=False)


class ArtifactKind(StrEnum):
    """Closed set of code-owned artifact kinds and their payload schema versions."""

    TIMESERIES = "timeseries:v1"
    RESPONSE_TABLE = "response_table:v1"
    KPI = "kpi:v1"
    MARKDOWN = "markdown:v1"


class ArtifactManifestKind(StrEnum):
    """Closed set of typed artifact input manifests, one per family of evidence."""

    SERIES_SELECTION = "series_selection:v1"
    PREPARED_STUDY = "prepared_study:v1"
    CITATIONS = "citations:v1"


class ArtifactEdgeKind(StrEnum):
    """Closed set of normalized artifact dependency edges."""

    RUN = "run"
    ACQUISITION = "acquisition"
    DATA_SOURCE = "data_source"
    EXPERIMENT = "experiment"
    RESPONSE_RESULT = "response_result"
    MATERIALIZATION = "materialization"


class ArtifactRequestState(StrEnum):
    """Lifecycle of one durable asynchronous materialization request."""

    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


ARTIFACT_PAYLOAD_BYTES = 5 * 1024 * 1024
# ``payload_bytes`` is the canonical encoding preparation measured and refuses above.
# PostgreSQL renders jsonb back with a space after every ``:`` and ``,``, which is fewer
# than one extra byte per canonical byte, so twice the canonical ceiling is a backstop a
# payload preparation accepted can never reach and the 413 stays the binding refusal.
ARTIFACT_PAYLOAD_TEXT_BYTES = 2 * ARTIFACT_PAYLOAD_BYTES
ARTIFACT_SPEC_BYTES = 256 * 1024
# Each edge kind names exactly the identity columns it is defined by; every other
# identity column is required to stay null, so one composite foreign key per kind is the
# only chain that can be satisfied and a dependency read can never return an identity
# this edge's kind does not pin.
_ARTIFACT_EDGE_IDENTITY_COLUMNS = (
    "run_id",
    "acquisition_id",
    "data_source_id",
    "source_sha256",
    "experiment_id",
    "response_id",
    "spec_version_id",
    "analysis_run_id",
    "analysis_result_id",
    "scientific_input_manifest_id",
    "materialization_id",
    "data_revision",
    "context_revision",
    "catalogue_epoch",
    "digest",
)
_ARTIFACT_EDGE_KIND_COLUMNS = {
    "run": (("run_id", "data_revision"), ("catalogue_epoch",)),
    "acquisition": (("run_id", "acquisition_id"), ()),
    "data_source": (("data_source_id", "source_sha256"), ()),
    "experiment": (("experiment_id", "context_revision"), ("catalogue_epoch",)),
    "response_result": (
        (
            "experiment_id",
            "response_id",
            "spec_version_id",
            "analysis_run_id",
            "analysis_result_id",
            "scientific_input_manifest_id",
            "run_id",
            "data_revision",
        ),
        ("catalogue_epoch",),
    ),
    "materialization": (("materialization_id", "digest"), ()),
}


def _artifact_edge_shape() -> str:
    """Render the one-shape-per-kind check the artifact graph migration installs."""
    branches = []
    for kind, (required, permitted) in _ARTIFACT_EDGE_KIND_COLUMNS.items():
        terms = [f"edge_kind = '{kind}'"]
        terms.extend(f"{column} IS NOT NULL" for column in required)
        terms.extend(
            f"{column} IS NULL"
            for column in _ARTIFACT_EDGE_IDENTITY_COLUMNS
            if column not in required and column not in permitted
        )
        branches.append("(" + " AND ".join(terms) + ")")
    return " OR ".join(branches)


_ARTIFACT_EDGE_SHAPE = _artifact_edge_shape()
_ARTIFACT_AUTHORITY = (
    "(credential_kind = 'session' AND principal_type = 'user' AND session_id IS NOT NULL "
    "AND credential_expires_at IS NOT NULL AND api_key_fingerprint IS NULL) OR "
    "(credential_kind = 'api_key' AND principal_type = 'service' AND session_id IS NULL "
    "AND credential_expires_at IS NULL AND api_key_fingerprint IS NOT NULL "
    "AND api_key_fingerprint ~ '^[0-9a-f]{64}$') OR "
    "(credential_kind = 'development' AND session_id IS NULL "
    "AND credential_expires_at IS NULL AND api_key_fingerprint IS NULL) OR "
    # An agent acting under a human's delegation attributes the work to that human
    # and carries the delegation's own expiry, with no session and no api key.
    "(credential_kind = 'delegated' AND principal_type = 'user' AND session_id IS NULL "
    "AND credential_expires_at IS NOT NULL AND api_key_fingerprint IS NULL)"
)


class Artifact(Base):
    """Workspace-owned saved-evidence identity whose heads name its own version chain.

    A database trigger refuses deletion, freezes identity and attribution, requires
    ``record_revision`` to advance on every update and refuses any change once archived.
    The two head pointers are deferrable composite foreign keys, so one transaction
    creates the artifact, its first version and that version's materialization.

    Attributes:
        id: Artifact identity.
        workspace_id: Workspace owning the artifact.
        kind: Code-owned artifact kind, shared by every version through a composite key.
        title: Current display title, refreshed by publishing a new version.
        state: ``active`` or ``archived``; successful evidence is never deleted.
        record_revision: Precondition counter advanced once per committed change.
        version_count: Number of versions published so far.
        head_version_id: Current definition, which must belong to this artifact.
        head_materialization_id: Current evidence, which must belong to the head version.
        principal_id: Server-derived creating identity.
        principal_type: Human or service identity discriminator.
        actor_name: Creating display name.
        credential_kind: Session, API key or registered development authentication.
        session_id: Session family, when session-authenticated.
        credential_expires_at: Signed access expiry frozen at creation.
        api_key_fingerprint: SHA-256 of the verifier, never the verifier itself.
        created_at: Creation time.
        archived_at: Archive time, set exactly when the state is archived.
    """

    __tablename__ = "artifacts"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_artifacts_id_workspace"),
        UniqueConstraint("id", "workspace_id", "kind", name="uq_artifacts_id_workspace_kind"),
        CheckConstraint(vocabulary_check("kind", ArtifactKind), name="chk_artifacts_kind"),
        CheckConstraint(
            "state IN ('active','archived') AND (state = 'archived') = (archived_at IS NOT NULL)",
            name="chk_artifacts_state",
        ),
        CheckConstraint(
            "record_revision > 0 AND version_count >= 0 "
            "AND (head_version_id IS NULL) = (version_count = 0) "
            "AND (head_materialization_id IS NULL OR head_version_id IS NOT NULL)",
            name="chk_artifacts_counters",
        ),
        CheckConstraint("length(title) BETWEEN 1 AND 200", name="chk_artifacts_title"),
        CheckConstraint("principal_type IN ('user','service')", name="chk_artifacts_principal"),
        CheckConstraint(_ARTIFACT_AUTHORITY, name="chk_artifacts_authority"),
        ForeignKeyConstraint(
            ["head_version_id", "id", "workspace_id"],
            [
                "artifact_versions.id",
                "artifact_versions.artifact_id",
                "artifact_versions.workspace_id",
            ],
            name="artifacts_head_version_fkey",
            ondelete="RESTRICT",
            deferrable=True,
            initially="DEFERRED",
            use_alter=True,
        ),
        ForeignKeyConstraint(
            ["head_materialization_id", "head_version_id", "id", "workspace_id"],
            [
                "artifact_materializations.id",
                "artifact_materializations.version_id",
                "artifact_materializations.artifact_id",
                "artifact_materializations.workspace_id",
            ],
            name="artifacts_head_materialization_fkey",
            ondelete="RESTRICT",
            deferrable=True,
            initially="DEFERRED",
            use_alter=True,
        ),
        Index(
            "idx_artifacts_workspace_active",
            "workspace_id",
            "created_at",
            "id",
            postgresql_where=text("state = 'active'"),
        ),
    )
    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    kind = Column(String(24), nullable=False)
    title = Column(String(200), nullable=False)
    state = Column(String(10), nullable=False, server_default=text("'active'"))
    record_revision = Column(BigInteger, nullable=False, server_default=text("1"))
    version_count = Column(Integer, nullable=False, server_default=text("0"))
    head_version_id = Column(UUID(as_uuid=True), nullable=True)
    head_materialization_id = Column(UUID(as_uuid=True), nullable=True)
    principal_id = Column(UUID(as_uuid=True), nullable=False)
    principal_type = Column(String(10), nullable=False)
    actor_name = Column(String(255), nullable=False)
    credential_kind = Column(String(12), nullable=False)
    session_id = Column(UUID(as_uuid=True), nullable=True)
    credential_expires_at = Column(TIMESTAMP(timezone=True), nullable=True)
    api_key_fingerprint = Column(String(64), nullable=True)
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    archived_at = Column(TIMESTAMP(timezone=True), nullable=True)


class ArtifactVersion(Base):
    """One immutable artifact definition: kind, title, canonical spec and definition hash.

    A database trigger refuses every UPDATE and DELETE. The composite foreign key to
    ``artifacts`` carries the kind, so a version can never describe a different kind
    from the artifact that owns it.

    Attributes:
        id: Version identity.
        artifact_id: Artifact this definition belongs to.
        workspace_id: Shared workspace owner of artifact and version.
        kind: Kind of the owning artifact, enforced relationally.
        version_number: Monotone ordinal within the artifact, from 1.
        title: Title frozen into this definition.
        spec_schema_version: Closed definition schema version.
        spec: Canonical normalized scientific and presentation specification.
        definition_hash: SHA-256 of the canonical definition, computed by the backend.
        principal_id: Server-derived authoring identity.
        principal_type: Human or service identity discriminator.
        actor_name: Authoring display name.
        credential_kind: Session, API key or registered development authentication.
        session_id: Session family, when session-authenticated.
        credential_expires_at: Signed access expiry frozen at authoring.
        api_key_fingerprint: SHA-256 of the verifier, never the verifier itself.
        created_at: Publication time of this definition.
    """

    __tablename__ = "artifact_versions"
    __table_args__ = (
        UniqueConstraint(
            "id", "artifact_id", "workspace_id", name="uq_artifact_versions_id_parent"
        ),
        UniqueConstraint("id", "workspace_id", name="uq_artifact_versions_id_workspace"),
        UniqueConstraint("artifact_id", "version_number", name="uq_artifact_versions_number"),
        CheckConstraint(
            "version_number > 0 AND spec_schema_version = 1 "
            "AND definition_hash ~ '^[0-9a-f]{64}$' AND length(title) BETWEEN 1 AND 200",
            name="chk_artifact_versions_identity",
        ),
        CheckConstraint(
            "jsonb_typeof(spec) = 'object' "
            f"AND octet_length(spec::text) <= {ARTIFACT_SPEC_BYTES}",
            name="chk_artifact_versions_spec",
        ),
        CheckConstraint(
            "principal_type IN ('user','service')", name="chk_artifact_versions_principal"
        ),
        CheckConstraint(_ARTIFACT_AUTHORITY, name="chk_artifact_versions_authority"),
        ForeignKeyConstraint(
            ["artifact_id", "workspace_id", "kind"],
            ["artifacts.id", "artifacts.workspace_id", "artifacts.kind"],
            name="artifact_versions_artifact_fkey",
            ondelete="RESTRICT",
        ),
    )
    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    artifact_id = Column(UUID(as_uuid=True), nullable=False)
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    kind = Column(String(24), nullable=False)
    version_number = Column(Integer, nullable=False)
    title = Column(String(200), nullable=False)
    spec_schema_version = Column(SmallInteger, nullable=False)
    spec = Column(JSONB, nullable=False)
    definition_hash = Column(String(64), nullable=False)
    principal_id = Column(UUID(as_uuid=True), nullable=False)
    principal_type = Column(String(10), nullable=False)
    actor_name = Column(String(255), nullable=False)
    credential_kind = Column(String(12), nullable=False)
    session_id = Column(UUID(as_uuid=True), nullable=True)
    credential_expires_at = Column(TIMESTAMP(timezone=True), nullable=True)
    api_key_fingerprint = Column(String(64), nullable=True)
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class ArtifactInputManifest(Base):
    """Immutable frozen input identity of one materialization, with its own edge set.

    This is the honest typed manifest for evidence a scalar manifest cannot describe,
    such as a multi-run reduced series selection. It never replaces or relaxes
    ``ScientificInputManifest``, whose schema covers one scalar execution of one run.
    A database trigger refuses every UPDATE and DELETE.

    Attributes:
        id: Manifest identity.
        workspace_id: Workspace owning every edge in this manifest.
        manifest_kind: Which typed input family the manifest describes.
        schema_version: Closed manifest schema version.
        root_sha256: Canonical digest of the selection and its ordered edges.
        selection: Normalized effective query, with request defaults made explicit.
        catalog_fingerprint: Catalogue content fingerprint consumed, when scientific.
        catalogue_epoch: Catalogue epoch consumed, when scientific.
        edge_count: Exact dependency edge cardinality.
        discovered_series_count: Series discovered before the point budget, for series.
        original_point_count: Eligible observations behind the retained payload.
        retained_point_count: Observations the payload actually carries.
        reduction_algorithm: Display reduction that produced the retained points.
        reduction_version: Version of that reduction.
        created_at: Manifest publication time.
    """

    __tablename__ = "artifact_input_manifests"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_artifact_input_manifests_id_workspace"),
        CheckConstraint(
            vocabulary_check("manifest_kind", ArtifactManifestKind)
            + " AND schema_version = 1 AND root_sha256 ~ '^[0-9a-f]{64}$'",
            name="chk_artifact_input_manifests_identity",
        ),
        CheckConstraint(
            "jsonb_typeof(selection) = 'object' "
            f"AND octet_length(selection::text) <= {ARTIFACT_SPEC_BYTES}",
            name="chk_artifact_input_manifests_selection",
        ),
        CheckConstraint(
            "edge_count BETWEEN 0 AND 4096 "
            "AND (discovered_series_count IS NULL OR discovered_series_count >= 0) "
            "AND (original_point_count IS NULL OR original_point_count >= 0) "
            "AND (retained_point_count IS NULL OR retained_point_count >= 0) "
            "AND (retained_point_count IS NULL OR original_point_count IS NULL "
            "OR retained_point_count <= original_point_count) "
            "AND (reduction_algorithm IS NULL) = (reduction_version IS NULL) "
            "AND (catalog_fingerprint IS NULL OR catalogue_epoch IS NOT NULL) "
            "AND (catalogue_epoch IS NULL OR catalogue_epoch >= 0)",
            name="chk_artifact_input_manifests_counters",
        ),
    )
    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    manifest_kind = Column(String(32), nullable=False)
    schema_version = Column(SmallInteger, nullable=False)
    root_sha256 = Column(String(64), nullable=False)
    selection = Column(JSONB, nullable=False)
    catalog_fingerprint = Column(String(64), nullable=True)
    catalogue_epoch = Column(BigInteger, nullable=True)
    edge_count = Column(Integer, nullable=False)
    discovered_series_count = Column(Integer, nullable=True)
    original_point_count = Column(BigInteger, nullable=True)
    retained_point_count = Column(BigInteger, nullable=True)
    reduction_algorithm = Column(String(16), nullable=True)
    reduction_version = Column(SmallInteger, nullable=True)
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class ArtifactMaterialization(Base):
    """Immutable saved evidence of one artifact version under one frozen input vector.

    The payload is exactly what a renderer receives; nothing fetches current data on
    read. A database trigger refuses every UPDATE and DELETE, so an existing payload,
    hash or pin cannot change when the artifact is versioned, refreshed or archived.
    Semantic deduplication is ``(version_id, dedup_key)``, which covers definition,
    inputs and frozen presentation; it is not the transport idempotency key.

    Attributes:
        id: Materialization identity.
        artifact_id: Artifact owning the version.
        version_id: Definition this evidence was produced from.
        workspace_id: Shared workspace owner of artifact, version and manifest.
        input_manifest_id: Frozen input identity and dependency edges consumed.
        payload: Bounded canonical rendered evidence.
        payload_bytes: Exact canonical byte length of the payload.
        payload_hash: SHA-256 of the canonical payload, computed by the backend.
        presentation_hash: SHA-256 of the frozen presentation the payload was captured under.
        input_vector_hash: SHA-256 of the ordered frozen input identities.
        dedup_key: Definition, input and presentation identity used for semantic reuse.
        warnings: Exact warnings captured with the evidence.
        renderer_profile: Declared render profile the payload targets.
        renderer_build: Build identity of the payload schema that produced it.
        captured_at: When preparation read its scientific snapshot.
        publishing_transaction_id: Server-owned transaction identity, including savepoints.
        created_at: Insertion time inside the command transaction.
    """

    __tablename__ = "artifact_materializations"
    __table_args__ = (
        UniqueConstraint(
            "id", "version_id", "artifact_id", "workspace_id", name="uq_artifact_mat_id_parent"
        ),
        UniqueConstraint("id", "workspace_id", name="uq_artifact_mat_id_workspace"),
        UniqueConstraint("version_id", "dedup_key", name="uq_artifact_mat_dedup"),
        CheckConstraint(
            "payload_hash ~ '^[0-9a-f]{64}$' AND presentation_hash ~ '^[0-9a-f]{64}$' "
            "AND input_vector_hash ~ '^[0-9a-f]{64}$' AND dedup_key ~ '^[0-9a-f]{64}$'",
            name="chk_artifact_mat_digests",
        ),
        CheckConstraint(
            "jsonb_typeof(payload) = 'object' "
            f"AND payload_bytes BETWEEN 1 AND {ARTIFACT_PAYLOAD_BYTES} "
            f"AND octet_length(payload::text) <= {ARTIFACT_PAYLOAD_TEXT_BYTES}",
            name="chk_artifact_mat_payload",
        ),
        CheckConstraint(
            "jsonb_typeof(warnings) = 'array' AND octet_length(warnings::text) <= 65536",
            name="chk_artifact_mat_warnings",
        ),
        ForeignKeyConstraint(
            ["version_id", "artifact_id", "workspace_id"],
            [
                "artifact_versions.id",
                "artifact_versions.artifact_id",
                "artifact_versions.workspace_id",
            ],
            name="artifact_materializations_version_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["input_manifest_id", "workspace_id"],
            ["artifact_input_manifests.id", "artifact_input_manifests.workspace_id"],
            name="artifact_materializations_manifest_fkey",
            ondelete="RESTRICT",
        ),
        Index("idx_artifact_mat_version", "version_id", "created_at", "id"),
    )
    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    artifact_id = Column(UUID(as_uuid=True), nullable=False)
    version_id = Column(UUID(as_uuid=True), nullable=False)
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    input_manifest_id = Column(UUID(as_uuid=True), nullable=False)
    payload = Column(JSONB, nullable=False)
    payload_bytes = Column(Integer, nullable=False)
    payload_hash = Column(String(64), nullable=False)
    presentation_hash = Column(String(64), nullable=False)
    input_vector_hash = Column(String(64), nullable=False)
    dedup_key = Column(String(64), nullable=False)
    warnings = Column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    renderer_profile = Column(String(32), nullable=False)
    renderer_build = Column(String(64), nullable=False)
    captured_at = Column(TIMESTAMP(timezone=True), nullable=False)
    publishing_transaction_id = Column(
        BigInteger, nullable=False, server_default=text("txid_current()")
    )
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class ArtifactDependency(Base):
    """One normalized same-workspace dependency edge of an artifact input manifest.

    Each edge kind names exactly the identity columns that define it and leaves the
    rest null, so its one composite foreign key is the only chain that can be
    satisfied: an acquisition edge names its own run, a response-result edge names the
    execution, that execution's own result, that execution's own scalar manifest, and
    the exact spec version of its own response in its own study. Every reference is
    ``ON DELETE RESTRICT``, so pinned evidence cannot be removed while an artifact still
    cites it. Database triggers refuse UPDATE, DELETE and TRUNCATE.

    Attributes:
        manifest_id: Input manifest owning the ordered edge set.
        ordinal: Zero-based position within that manifest.
        workspace_id: Shared workspace owner of the manifest and the referenced row.
        edge_kind: Which identity family this edge names.
        run_id: Consumed run, for run, acquisition and response-result edges.
        acquisition_id: Consumed acquisition of that run.
        data_source_id: Consumed source whose parser and checksum evidence was frozen.
        source_sha256: Verified source digest frozen at capture.
        experiment_id: Study consumed by a prepared response or table.
        response_id: Stable response identity consumed.
        spec_version_id: Immutable response spec version consumed.
        analysis_run_id: Immutable scalar execution consumed.
        analysis_result_id: That execution's single result.
        scientific_input_manifest_id: That execution's own retained input manifest.
        materialization_id: Cited artifact evidence, for narrative citations.
        data_revision: Run scientific revision frozen at capture.
        context_revision: Experiment context revision frozen at capture.
        catalogue_epoch: Catalogue epoch frozen at capture.
        digest: Frozen payload hash of a cited materialization.
    """

    __tablename__ = "artifact_dependencies"
    __table_args__ = (
        CheckConstraint(
            vocabulary_check("edge_kind", ArtifactEdgeKind), name="chk_artifact_dep_kind"
        ),
        CheckConstraint("ordinal BETWEEN 0 AND 4095", name="chk_artifact_dep_ordinal"),
        CheckConstraint(_ARTIFACT_EDGE_SHAPE, name="chk_artifact_dep_shape"),
        CheckConstraint(
            "(source_sha256 IS NULL OR source_sha256 ~ '^[0-9a-f]{64}$') "
            "AND (digest IS NULL OR digest ~ '^[0-9a-f]{64}$') "
            "AND (data_revision IS NULL OR data_revision >= 0) "
            "AND (context_revision IS NULL OR context_revision >= 0) "
            "AND (catalogue_epoch IS NULL OR catalogue_epoch >= 0)",
            name="chk_artifact_dep_evidence",
        ),
        ForeignKeyConstraint(
            ["manifest_id", "workspace_id"],
            ["artifact_input_manifests.id", "artifact_input_manifests.workspace_id"],
            name="artifact_dependencies_manifest_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="artifact_dependencies_run_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["acquisition_id", "workspace_id", "run_id"],
            ["acquisitions.id", "acquisitions.workspace_id", "acquisitions.run_id"],
            name="artifact_dependencies_acquisition_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["data_source_id", "workspace_id"],
            ["data_sources.id", "data_sources.workspace_id"],
            name="artifact_dependencies_data_source_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["experiment_id", "workspace_id"],
            ["experiments.id", "experiments.workspace_id"],
            name="artifact_dependencies_experiment_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["spec_version_id", "response_id", "experiment_id", "workspace_id"],
            [
                "experiment_response_spec_versions.id",
                "experiment_response_spec_versions.response_id",
                "experiment_response_spec_versions.experiment_id",
                "experiment_response_spec_versions.workspace_id",
            ],
            name="artifact_dependencies_spec_version_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["analysis_run_id", "run_id", "workspace_id"],
            ["analysis_runs.id", "analysis_runs.run_id", "analysis_runs.workspace_id"],
            name="artifact_dependencies_analysis_run_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["analysis_result_id", "analysis_run_id"],
            ["analysis_results.id", "analysis_results.analysis_run_id"],
            name="artifact_dependencies_analysis_result_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["analysis_run_id", "scientific_input_manifest_id"],
            ["analysis_runs.id", "analysis_runs.input_manifest_id"],
            name="artifact_dependencies_scalar_manifest_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["materialization_id", "workspace_id"],
            ["artifact_materializations.id", "artifact_materializations.workspace_id"],
            name="artifact_dependencies_materialization_fkey",
            ondelete="RESTRICT",
        ),
        Index(
            "idx_artifact_dependencies_data_source",
            "data_source_id",
            postgresql_where=text("data_source_id IS NOT NULL"),
        ),
        Index(
            "uq_artifact_dependencies_identity",
            "manifest_id",
            "edge_kind",
            "run_id",
            "acquisition_id",
            "data_source_id",
            "experiment_id",
            "response_id",
            "analysis_result_id",
            "materialization_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
    )
    manifest_id = Column(UUID(as_uuid=True), primary_key=True)
    ordinal = Column(Integer, primary_key=True)
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    edge_kind = Column(String(20), nullable=False)
    run_id = Column(UUID(as_uuid=True), nullable=True)
    acquisition_id = Column(UUID(as_uuid=True), nullable=True)
    data_source_id = Column(UUID(as_uuid=True), nullable=True)
    source_sha256 = Column(String(64), nullable=True)
    experiment_id = Column(UUID(as_uuid=True), nullable=True)
    response_id = Column(UUID(as_uuid=True), nullable=True)
    spec_version_id = Column(UUID(as_uuid=True), nullable=True)
    analysis_run_id = Column(UUID(as_uuid=True), nullable=True)
    analysis_result_id = Column(UUID(as_uuid=True), nullable=True)
    scientific_input_manifest_id = Column(UUID(as_uuid=True), nullable=True)
    materialization_id = Column(UUID(as_uuid=True), nullable=True)
    data_revision = Column(BigInteger, nullable=True)
    context_revision = Column(BigInteger, nullable=True)
    catalogue_epoch = Column(BigInteger, nullable=True)
    digest = Column(String(64), nullable=True)


class ArtifactMaterializationRequest(Base):
    """Durable typed request for preparation too expensive to complete inside a command.

    The request stores the exact intended definition, the version it may publish to and
    the head it expected, so a completion that arrives after a newer head exists is
    refused rather than installed. A database trigger freezes identity and attribution,
    requires ``control_revision`` to advance, and refuses any change once terminal.
    Success can only name a materialization of exactly ``target_version_id``, which the
    composite foreign key enforces.

    Attributes:
        id: Request identity.
        workspace_id: Workspace of the artifact.
        artifact_id: Artifact whose evidence is being prepared.
        target_version_id: Definition this request may publish evidence for.
        expected_head_materialization_id: Head observed when the request was accepted.
        kind: Artifact kind pinned at admission.
        request_digest: SHA-256 of the canonical intended definition and input vector.
        intent: Frozen normalized definition and bindings the attempt must prepare.
        receipt_id: Command receipt that admitted the request.
        principal_id: Server-derived initiating identity.
        principal_type: Human or service identity discriminator.
        actor_name: Initiating display name.
        credential_kind: Session, API key or registered development authentication.
        session_id: Session family to recheck, when session-authenticated.
        credential_expires_at: Signed access expiry, rechecked before publication.
        api_key_fingerprint: SHA-256 of the verifier, never the verifier itself.
        state: ``ArtifactRequestState``.
        failure_code: Closed safe reason when failed.
        attempt_count: Attempts claimed so far, at most three.
        materialization_id: Immutable evidence published on success.
        control_revision: Public counter advanced once per state change.
        cancel_requested_at: When cancellation was requested, if ever.
        created_at: Admission time.
        finished_at: Terminal time.
    """

    __tablename__ = "artifact_materialization_requests"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_artifact_requests_id_workspace"),
        CheckConstraint(
            vocabulary_check("state", ArtifactRequestState), name="chk_artifact_requests_state"
        ),
        CheckConstraint(
            "(state IN ('succeeded','failed','cancelled')) = (finished_at IS NOT NULL) "
            "AND (state = 'succeeded') = (materialization_id IS NOT NULL) "
            "AND (state = 'failed') = (failure_code IS NOT NULL) "
            "AND (state <> 'cancelled' OR cancel_requested_at IS NOT NULL) "
            "AND (state <> 'running' OR attempt_count > 0)",
            name="chk_artifact_requests_outcome",
        ),
        CheckConstraint(
            vocabulary_check("kind", ArtifactKind)
            + " AND request_digest ~ '^[0-9a-f]{64}$'"
            " AND attempt_count BETWEEN 0 AND 3 AND control_revision > 0",
            name="chk_artifact_requests_identity",
        ),
        CheckConstraint(
            "jsonb_typeof(intent) = 'object' "
            f"AND octet_length(intent::text) <= {ARTIFACT_SPEC_BYTES}",
            name="chk_artifact_requests_intent",
        ),
        CheckConstraint(
            "principal_type IN ('user','service')", name="chk_artifact_requests_principal"
        ),
        CheckConstraint(_ARTIFACT_AUTHORITY, name="chk_artifact_requests_authority"),
        ForeignKeyConstraint(
            ["target_version_id", "artifact_id", "workspace_id"],
            [
                "artifact_versions.id",
                "artifact_versions.artifact_id",
                "artifact_versions.workspace_id",
            ],
            name="artifact_requests_version_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["materialization_id", "target_version_id", "artifact_id", "workspace_id"],
            [
                "artifact_materializations.id",
                "artifact_materializations.version_id",
                "artifact_materializations.artifact_id",
                "artifact_materializations.workspace_id",
            ],
            name="artifact_requests_materialization_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["receipt_id", "workspace_id"],
            ["command_receipts.id", "command_receipts.workspace_id"],
            name="artifact_requests_receipt_fkey",
            ondelete="RESTRICT",
            deferrable=True,
            initially="DEFERRED",
        ),
        Index(
            "idx_artifact_requests_queued",
            "created_at",
            postgresql_where=text("state = 'queued'"),
        ),
        Index(
            "uq_artifact_requests_live_version",
            "target_version_id",
            unique=True,
            postgresql_where=text("state IN ('queued','running')"),
        ),
    )
    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    artifact_id = Column(UUID(as_uuid=True), nullable=False)
    target_version_id = Column(UUID(as_uuid=True), nullable=False)
    expected_head_materialization_id = Column(UUID(as_uuid=True), nullable=True)
    kind = Column(String(24), nullable=False)
    request_digest = Column(String(64), nullable=False)
    intent = Column(JSONB, nullable=False)
    receipt_id = Column(UUID(as_uuid=True), nullable=False)
    principal_id = Column(UUID(as_uuid=True), nullable=False)
    principal_type = Column(String(10), nullable=False)
    actor_name = Column(String(255), nullable=False)
    credential_kind = Column(String(12), nullable=False)
    session_id = Column(UUID(as_uuid=True), nullable=True)
    credential_expires_at = Column(TIMESTAMP(timezone=True), nullable=True)
    api_key_fingerprint = Column(String(64), nullable=True)
    state = Column(String(12), nullable=False, server_default=text("'queued'"))
    failure_code = Column(String(48), nullable=True)
    attempt_count = Column(SmallInteger, nullable=False, server_default=text("0"))
    materialization_id = Column(UUID(as_uuid=True), nullable=True)
    control_revision = Column(BigInteger, nullable=False, server_default=text("1"))
    cancel_requested_at = Column(TIMESTAMP(timezone=True), nullable=True)
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    finished_at = Column(TIMESTAMP(timezone=True), nullable=True)


class ArtifactMaterializationAttempt(Base):
    """One fenced claim of a materialization request by one supervisor process.

    Identity, token, host identity and the original absolute deadlines are immutable.
    The attempt occupies a workspace preparation slot until ``released_at``, which is
    only allowed once the attempt is finished and its child's exit is proven; clearing
    the registered database backend is not exit evidence.

    Attributes:
        id: Attempt identity.
        workspace_id: Workspace whose slot the attempt occupies.
        request_id: Claimed request.
        admission_id: Shared interactive preparation slot this attempt occupies.
        attempt_number: Claim ordinal within the request, from 1.
        token: Fence token a stale attempt can never match.
        service_instance_id: Supervisor service instance that claimed the request.
        host_boot_id: Kernel boot identity of the claiming host.
        pid_namespace_inode: PID namespace of the claiming service.
        supervisor_pid: Claiming supervisor process.
        supervisor_start_ticks: Kernel start ticks of that supervisor, proving PID identity.
        child_pid: Contained child process, once started.
        child_start_ticks: Kernel start ticks of that child, proving PID identity.
        claimed_at: Claim time.
        sql_deadline_at: Absolute preparation deadline, never renewed.
        wall_deadline_at: Absolute wall deadline, never renewed.
        lease_expires_at: Renewable heartbeat lease expiry.
        heartbeat_at: Last heartbeat.
        cancel_requested_at: When cancellation reached this attempt.
        backend_pid: Registered scientific database backend, while a snapshot is open.
        backend_start: Start time of that backend.
        backend_application_name: Application name that backend carries.
        finished_at: When the attempt stopped doing work.
        terminal_reason: Closed reason the attempt ended.
        exit_confirmed_at: When the child's exit was verified through its pidfd.
        released_at: When the slot was released.
    """

    __tablename__ = "artifact_materialization_attempts"
    __table_args__ = (
        UniqueConstraint("token", name="uq_artifact_attempts_token"),
        UniqueConstraint("admission_id", name="uq_artifact_attempts_admission"),
        UniqueConstraint("request_id", "attempt_number", name="uq_artifact_attempts_number"),
        CheckConstraint("attempt_number BETWEEN 1 AND 3", name="chk_artifact_attempts_number"),
        CheckConstraint(
            "claimed_at < sql_deadline_at AND sql_deadline_at <= wall_deadline_at "
            "AND lease_expires_at > claimed_at AND heartbeat_at >= claimed_at",
            name="chk_artifact_attempts_deadlines",
        ),
        CheckConstraint(
            "(child_pid IS NULL) = (child_start_ticks IS NULL) "
            "AND (child_pid IS NULL OR child_pid > 0) AND supervisor_pid > 0 "
            "AND supervisor_start_ticks >= 0 AND pid_namespace_inode > 0 "
            "AND (backend_pid IS NULL) = (backend_start IS NULL) "
            "AND (backend_pid IS NULL) = (backend_application_name IS NULL)",
            name="chk_artifact_attempts_process",
        ),
        CheckConstraint(
            "(finished_at IS NULL) = (terminal_reason IS NULL) "
            "AND (exit_confirmed_at IS NULL OR finished_at IS NOT NULL) "
            "AND (released_at IS NULL OR (finished_at IS NOT NULL "
            "AND exit_confirmed_at IS NOT NULL AND backend_pid IS NULL))",
            name="chk_artifact_attempts_terminal",
        ),
        ForeignKeyConstraint(
            ["request_id", "workspace_id"],
            [
                "artifact_materialization_requests.id",
                "artifact_materialization_requests.workspace_id",
            ],
            name="artifact_attempts_request_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["admission_id"],
            ["scientific_preparation_admissions.id"],
            name="artifact_attempts_admission_fkey",
            ondelete="RESTRICT",
        ),
        Index(
            "idx_artifact_attempts_occupancy",
            "workspace_id",
            postgresql_where=text("released_at IS NULL"),
        ),
    )
    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    request_id = Column(UUID(as_uuid=True), nullable=False)
    admission_id = Column(UUID(as_uuid=True), nullable=False)
    attempt_number = Column(SmallInteger, nullable=False)
    token = Column(UUID(as_uuid=True), nullable=False)
    service_instance_id = Column(UUID(as_uuid=True), nullable=False)
    host_boot_id = Column(UUID(as_uuid=True), nullable=False)
    pid_namespace_inode = Column(BigInteger, nullable=False)
    supervisor_pid = Column(Integer, nullable=False)
    supervisor_start_ticks = Column(BigInteger, nullable=False)
    child_pid = Column(Integer, nullable=True)
    child_start_ticks = Column(BigInteger, nullable=True)
    claimed_at = Column(TIMESTAMP(timezone=True), nullable=False)
    sql_deadline_at = Column(TIMESTAMP(timezone=True), nullable=False)
    wall_deadline_at = Column(TIMESTAMP(timezone=True), nullable=False)
    lease_expires_at = Column(TIMESTAMP(timezone=True), nullable=False)
    heartbeat_at = Column(TIMESTAMP(timezone=True), nullable=False)
    cancel_requested_at = Column(TIMESTAMP(timezone=True), nullable=True)
    backend_pid = Column(Integer, nullable=True)
    backend_start = Column(TIMESTAMP(timezone=True), nullable=True)
    backend_application_name = Column(String(64), nullable=True)
    finished_at = Column(TIMESTAMP(timezone=True), nullable=True)
    terminal_reason = Column(String(40), nullable=True)
    exit_confirmed_at = Column(TIMESTAMP(timezone=True), nullable=True)
    released_at = Column(TIMESTAMP(timezone=True), nullable=True)


class BoardMode(StrEnum):
    """How a board arranges its items."""

    GRID = "grid"
    DOCUMENT = "document"


class BoardItemBinding(StrEnum):
    """Whether an item follows its artifact's head or one frozen materialization."""

    CURRENT = "current"
    PINNED = "pinned"


class BoardItemOrigin(StrEnum):
    """Where a board item's definition came from, retained after an explicit detach."""

    MANUAL = "manual"
    TEMPLATE = "template"
    DETACHED = "detached"


BOARD_ITEM_LIMIT = 24
BOARD_LAYOUT_BYTES = 4 * 1024
BOARD_BINDINGS_BYTES = 16 * 1024
_BOARD_TEMPLATE_PROVENANCE = (
    "num_nulls(template_key, template_version, template_hash) IN (0, 3) "
    "AND (template_hash IS NULL OR template_hash ~ '^[0-9a-f]{64}$') "
    "AND (template_version IS NULL OR template_version > 0)"
)


class Board(Base):
    """Workspace-owned editable arrangement of saved artifacts and their narrative.

    A board holds identity, ordering, captions and citation pins; it never holds
    evidence. Its items name artifacts, so removing an item leaves the artifact, its
    versions and its dependency edges exactly as they were. A database trigger refuses
    deletion, freezes identity and attribution, requires ``record_revision`` to advance
    on every update and refuses any change once archived.

    Attributes:
        id: Board identity.
        workspace_id: Workspace owning the board and every item on it.
        title: Current display title.
        mode: ``grid`` or ``document`` arrangement.
        state: ``active`` or ``archived``; a board is archived, never deleted.
        record_revision: Precondition counter advanced once per committed change.
        item_count: Number of items currently placed on the board.
        template_key: Starter template that instantiated the board, when one did.
        template_version: Immutable version of that template.
        template_hash: SHA-256 of that template's canonical definition.
        template_bindings: Exact bindings the instantiation was given.
        principal_id: Server-derived creating identity.
        principal_type: Human or service identity discriminator.
        actor_name: Creating display name.
        credential_kind: Session, API key or registered development authentication.
        session_id: Session family, when session-authenticated.
        credential_expires_at: Signed access expiry frozen at creation.
        api_key_fingerprint: SHA-256 of the verifier, never the verifier itself.
        created_at: Creation time.
        archived_at: Archive time, set exactly when the state is archived.
    """

    __tablename__ = "boards"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_boards_id_workspace"),
        CheckConstraint(vocabulary_check("mode", BoardMode), name="chk_boards_mode"),
        CheckConstraint(
            "state IN ('active','archived') AND (state = 'archived') = (archived_at IS NOT NULL)",
            name="chk_boards_state",
        ),
        CheckConstraint(
            "record_revision > 0 "
            f"AND item_count BETWEEN 0 AND {BOARD_ITEM_LIMIT}",
            name="chk_boards_counters",
        ),
        CheckConstraint("length(title) BETWEEN 1 AND 200", name="chk_boards_title"),
        CheckConstraint(
            _BOARD_TEMPLATE_PROVENANCE
            + " AND (template_key IS NULL) = (template_bindings IS NULL) "
            "AND (template_bindings IS NULL OR (jsonb_typeof(template_bindings) = 'object' "
            f"AND octet_length(template_bindings::text) <= {BOARD_BINDINGS_BYTES}))",
            name="chk_boards_template",
        ),
        CheckConstraint("principal_type IN ('user','service')", name="chk_boards_principal"),
        CheckConstraint(_ARTIFACT_AUTHORITY, name="chk_boards_authority"),
        Index(
            "idx_boards_workspace_active",
            "workspace_id",
            "created_at",
            "id",
            postgresql_where=text("state = 'active'"),
        ),
    )
    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    title = Column(String(200), nullable=False)
    mode = Column(String(10), nullable=False)
    state = Column(String(10), nullable=False, server_default=text("'active'"))
    record_revision = Column(BigInteger, nullable=False, server_default=text("1"))
    item_count = Column(Integer, nullable=False, server_default=text("0"))
    template_key = Column(String(64), nullable=True)
    template_version = Column(Integer, nullable=True)
    template_hash = Column(String(64), nullable=True)
    template_bindings = Column(JSONB(none_as_null=True), nullable=True)
    principal_id = Column(UUID(as_uuid=True), nullable=False)
    principal_type = Column(String(10), nullable=False)
    actor_name = Column(String(255), nullable=False)
    credential_kind = Column(String(12), nullable=False)
    session_id = Column(UUID(as_uuid=True), nullable=True)
    credential_expires_at = Column(TIMESTAMP(timezone=True), nullable=True)
    api_key_fingerprint = Column(String(64), nullable=True)
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    archived_at = Column(TIMESTAMP(timezone=True), nullable=True)


class BoardItem(Base):
    """One placed artifact: its stable key, position, binding and presentation.

    The composite foreign key to ``artifacts`` carries the kind, so an item's recorded
    kind can never disagree with the artifact it shows. A pinned item names both the
    version and the materialization, and its composite foreign key admits only a
    materialization of that artifact's own version. There is no board reference column,
    so a board cannot contain another board.

    Attributes:
        id: Item identity, reused while the item keeps its key.
        board_id: Board this item is placed on.
        workspace_id: Shared workspace owner of board, item and artifact.
        item_key: Stable key the narrative cites and the client reorders by.
        position: Ordinal within the board, from 1.
        artifact_id: Artifact this item shows.
        kind: Kind of that artifact, enforced relationally.
        binding: ``current`` follows the artifact head, ``pinned`` freezes one evidence.
        pinned_version_id: Definition the pinned evidence belongs to.
        pinned_materialization_id: Frozen evidence a pinned item shows.
        caption: Authored caption displayed with the item.
        layout: Bounded closed presentation placement for the board mode.
        origin: ``manual``, ``template`` or an explicitly detached template item.
        template_key: Starter template that generated the item, retained after detach.
        template_version: Immutable version of that template.
        template_hash: SHA-256 of that template's canonical definition.
        template_slot: Template item key this board item was generated from.
        principal_id: Server-derived authoring identity.
        principal_type: Human or service identity discriminator.
        actor_name: Authoring display name.
        credential_kind: Session, API key or registered development authentication.
        session_id: Session family, when session-authenticated.
        credential_expires_at: Signed access expiry frozen at authoring.
        api_key_fingerprint: SHA-256 of the verifier, never the verifier itself.
        created_at: Placement time.
    """

    __tablename__ = "board_items"
    __table_args__ = (
        UniqueConstraint("board_id", "item_key", name="uq_board_items_key"),
        UniqueConstraint(
            "board_id",
            "position",
            name="uq_board_items_position",
            deferrable=True,
            initially="DEFERRED",
        ),
        UniqueConstraint(
            "board_id", "item_key", "artifact_id", name="uq_board_items_key_artifact"
        ),
        UniqueConstraint(
            "id", "board_id", "workspace_id", "kind", name="uq_board_items_id_parent_kind"
        ),
        CheckConstraint(
            "item_key ~ '^[a-z0-9][a-z0-9_-]{0,63}$' "
            f"AND position BETWEEN 1 AND {BOARD_ITEM_LIMIT} "
            "AND (caption IS NULL OR length(caption) BETWEEN 1 AND 500)",
            name="chk_board_items_identity",
        ),
        CheckConstraint(
            vocabulary_check("binding", BoardItemBinding)
            + " AND (binding = 'pinned') = (pinned_materialization_id IS NOT NULL) "
            "AND (pinned_materialization_id IS NULL) = (pinned_version_id IS NULL)",
            name="chk_board_items_binding",
        ),
        CheckConstraint(
            "jsonb_typeof(layout) = 'object' "
            f"AND octet_length(layout::text) <= {BOARD_LAYOUT_BYTES}",
            name="chk_board_items_layout",
        ),
        CheckConstraint(
            vocabulary_check("origin", BoardItemOrigin)
            + " AND (origin = 'manual') = (template_key IS NULL) "
            + " AND " + _BOARD_TEMPLATE_PROVENANCE
            + " AND (template_key IS NULL) = (template_slot IS NULL)",
            name="chk_board_items_origin",
        ),
        CheckConstraint(
            "principal_type IN ('user','service')", name="chk_board_items_principal"
        ),
        CheckConstraint(_ARTIFACT_AUTHORITY, name="chk_board_items_authority"),
        ForeignKeyConstraint(
            ["board_id", "workspace_id"],
            ["boards.id", "boards.workspace_id"],
            name="board_items_board_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["artifact_id", "workspace_id", "kind"],
            ["artifacts.id", "artifacts.workspace_id", "artifacts.kind"],
            name="board_items_artifact_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["pinned_materialization_id", "pinned_version_id", "artifact_id", "workspace_id"],
            [
                "artifact_materializations.id",
                "artifact_materializations.version_id",
                "artifact_materializations.artifact_id",
                "artifact_materializations.workspace_id",
            ],
            name="board_items_pinned_fkey",
            ondelete="RESTRICT",
        ),
        Index("idx_board_items_board_position", "board_id", "position"),
    )
    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    board_id = Column(UUID(as_uuid=True), nullable=False)
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    item_key = Column(String(64), nullable=False)
    position = Column(Integer, nullable=False)
    artifact_id = Column(UUID(as_uuid=True), nullable=False)
    kind = Column(String(24), nullable=False)
    binding = Column(String(8), nullable=False)
    pinned_version_id = Column(UUID(as_uuid=True), nullable=True)
    pinned_materialization_id = Column(UUID(as_uuid=True), nullable=True)
    caption = Column(String(500), nullable=True)
    layout = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    origin = Column(String(10), nullable=False)
    template_key = Column(String(64), nullable=True)
    template_version = Column(Integer, nullable=True)
    template_hash = Column(String(64), nullable=True)
    template_slot = Column(String(64), nullable=True)
    principal_id = Column(UUID(as_uuid=True), nullable=False)
    principal_type = Column(String(10), nullable=False)
    actor_name = Column(String(255), nullable=False)
    credential_kind = Column(String(12), nullable=False)
    session_id = Column(UUID(as_uuid=True), nullable=True)
    credential_expires_at = Column(TIMESTAMP(timezone=True), nullable=True)
    api_key_fingerprint = Column(String(64), nullable=True)
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class BoardCitation(Base):
    """One narrative citation: a same-board evidence key and the exact evidence pinned.

    ``narrative_kind`` is fixed at ``markdown:v1`` and carried into the composite key to
    the citing item, so only a narrative item can hold citations. The evidence key and
    the cited artifact are one composite key into ``board_items``, so a citation can
    never name evidence that is not on this board, and the cited materialization's own
    composite key ties it to that item's artifact and version. Refreshing the cited
    artifact leaves this row untouched: rebinding is a new narrative version and a new
    board revision, never a silent move.

    Attributes:
        id: Citation identity.
        board_id: Board both the citing and the cited item belong to.
        workspace_id: Shared workspace owner of board, items and evidence.
        item_id: Narrative item that carries the citation.
        narrative_kind: Kind of the citing item, fixed at ``markdown:v1``.
        ordinal: Order of the citation within its narrative, from 0.
        evidence_item_key: Stable key of the cited item on this board.
        cited_artifact_id: Artifact that item shows.
        cited_version_id: Definition the cited evidence belongs to.
        cited_materialization_id: Exact frozen evidence the narrative was written against.
        cited_payload_hash: Payload digest of that evidence at authoring time.
        created_at: Authoring time of this pin.
    """

    __tablename__ = "board_citations"
    __table_args__ = (
        UniqueConstraint("item_id", "ordinal", name="uq_board_citations_ordinal"),
        CheckConstraint(
            "narrative_kind = 'markdown:v1' AND ordinal BETWEEN 0 AND 255 "
            "AND cited_payload_hash ~ '^[0-9a-f]{64}$'",
            name="chk_board_citations_identity",
        ),
        ForeignKeyConstraint(
            ["item_id", "board_id", "workspace_id", "narrative_kind"],
            [
                "board_items.id",
                "board_items.board_id",
                "board_items.workspace_id",
                "board_items.kind",
            ],
            name="board_citations_item_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["board_id", "evidence_item_key", "cited_artifact_id"],
            ["board_items.board_id", "board_items.item_key", "board_items.artifact_id"],
            name="board_citations_evidence_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["cited_materialization_id", "cited_version_id", "cited_artifact_id", "workspace_id"],
            [
                "artifact_materializations.id",
                "artifact_materializations.version_id",
                "artifact_materializations.artifact_id",
                "artifact_materializations.workspace_id",
            ],
            name="board_citations_evidence_pin_fkey",
            ondelete="RESTRICT",
        ),
    )
    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    board_id = Column(UUID(as_uuid=True), nullable=False)
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    item_id = Column(UUID(as_uuid=True), nullable=False)
    narrative_kind = Column(String(24), nullable=False)
    ordinal = Column(SmallInteger, nullable=False)
    evidence_item_key = Column(String(64), nullable=False)
    cited_artifact_id = Column(UUID(as_uuid=True), nullable=False)
    cited_version_id = Column(UUID(as_uuid=True), nullable=False)
    cited_materialization_id = Column(UUID(as_uuid=True), nullable=False)
    cited_payload_hash = Column(String(64), nullable=False)
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class ScreeningImportMode(StrEnum):
    """Which scientific claim one source row makes; supplied by the reviewer, never inferred.

    Plate location, run name, factor setting and well count are all silent about
    independence, so neither member is derived from the file.
    """

    CULTURE_ENDPOINT = "culture_endpoint:v1"
    SAMPLE_ASSAY = "sample_assay:v1"


class ScreeningPlateFormat(StrEnum):
    """Declared plate geometry bounding the wells one import may name."""

    PLATE_96 = "96"
    PLATE_384 = "384"


class ScreeningImportState(StrEnum):
    """Operational progress of one import batch; expiry is a time, not a state."""

    PREVIEWED = "previewed"
    QUEUED = "queued"
    RUNNING = "running"
    PUBLISHED = "published"
    FAILED = "failed"


SCREENING_IMPORT_TERMINAL_STATES = frozenset(
    {ScreeningImportState.PUBLISHED, ScreeningImportState.FAILED}
)
SCREENING_WELL_PATTERN = "^[A-P](0[1-9]|1[0-9]|2[0-4])$"


class ScreeningImportBatch(Base):
    """One reviewed screening file, its mapping, and the single publication it may produce.

    The accepted identity is workspace, experiment, mode, file digest, mapping digest and
    parser version: previewing the same bytes under the same mapping revalidates this row
    rather than retaining a second copy, and a completed commit returns its original
    result manifest permanently. The batch carries its own job control because an import
    has no ``DataSource`` until it publishes; nothing here borrows an ingestion job.

    Attributes:
        id: Batch identity named by the commit receipt and the worker payload.
        workspace_id: Required direct workspace owner shared by every referenced row.
        experiment_id: Study the rows are imported into.
        mode: ``ScreeningImportMode`` supplied and reviewed by the requester.
        parser_version: Parser implementation that produced the normalized manifest.
        plate_format: ``ScreeningPlateFormat`` bounding every named well.
        uploaded_file_id: Retained source bytes owned by this workspace.
        file_sha256: Digest of the complete retained bytes.
        byte_length: Exact retained byte count.
        mapping: Approved metric/unit identities and the method and quality policy.
        mapping_digest: SHA-256 of the canonical mapping.
        manifest_digest: SHA-256 of the canonical normalized manifest.
        row_count: Data rows the parser accepted.
        mapped_metric_count: Mapped metric columns the mapping declares.
        problem_count: Total problems found; any problem blocks commit.
        state: ``ScreeningImportState``.
        principal_id: Server-derived initiating identity.
        principal_type: Human or service identity discriminator.
        actor_name: Initiating display name retained for authored history.
        credential_kind: Session, API key, or registered development authentication.
        session_id: Session family to recheck, when session-authenticated.
        credential_expires_at: Signed access expiration, rechecked before publication.
        api_key_fingerprint: SHA-256 of the verifier, never the verifier itself.
        receipt_id: Commit command receipt, absent while the batch is only previewed.
        expected_record_revision: Experiment record revision the requester named at commit.
        expected_context_revision: Experiment context revision at commit.
        result_manifest: Immutable published counts and identities.
        result_digest: SHA-256 of the canonical result manifest.
        failure_code: Closed safe reason when the batch failed.
        failure_detail: Bounded originating refusal and its figures, for an operator.
        control_revision: Public counter advanced once per state change.
        expires_at: Instant after which an unpublished preview may no longer be committed.
        available_at: Earliest instant a worker may claim the batch.
        created_at: Preview time.
        committed_at: Admission time.
        published_at: Publication time.
    """

    __tablename__ = "screening_import_batches"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id", "experiment_id", "mode", "file_sha256", "mapping_digest",
            "parser_version",
            name="uq_screening_import_batches_identity",
        ),
        UniqueConstraint("id", "workspace_id", name="uq_screening_import_batches_id_workspace"),
        UniqueConstraint(
            "id", "experiment_id", "workspace_id",
            name="uq_screening_import_batches_id_experiment_workspace",
        ),
        UniqueConstraint("id", "mode", name="uq_screening_import_batches_id_mode"),
        CheckConstraint(
            vocabulary_check("mode", ScreeningImportMode), name="chk_screening_batches_mode"
        ),
        CheckConstraint(
            vocabulary_check("state", ScreeningImportState), name="chk_screening_batches_state"
        ),
        CheckConstraint(
            vocabulary_check("plate_format", ScreeningPlateFormat),
            name="chk_screening_batches_plate_format",
        ),
        CheckConstraint(
            "file_sha256 ~ '^[0-9a-f]{64}$' AND mapping_digest ~ '^[0-9a-f]{64}$' "
            "AND manifest_digest ~ '^[0-9a-f]{64}$' "
            "AND (result_digest IS NULL OR result_digest ~ '^[0-9a-f]{64}$')",
            name="chk_screening_batches_digests",
        ),
        CheckConstraint(
            "byte_length BETWEEN 1 AND 16777216 AND row_count BETWEEN 1 AND 500 "
            "AND mapped_metric_count BETWEEN 1 AND 12 AND problem_count >= 0 "
            "AND control_revision >= 0",
            name="chk_screening_batches_limits",
        ),
        CheckConstraint(
            "problem_count = 0 OR state = 'previewed'",
            name="chk_screening_batches_problems_block_commit",
        ),
        CheckConstraint(
            "(state = 'previewed') = (receipt_id IS NULL) "
            "AND (receipt_id IS NULL) = (committed_at IS NULL) "
            "AND (receipt_id IS NULL) = (expected_record_revision IS NULL) "
            "AND (receipt_id IS NULL) = (expected_context_revision IS NULL)",
            name="chk_screening_batches_commit_fields",
        ),
        CheckConstraint(
            "(state = 'published') = (result_manifest IS NOT NULL) "
            "AND (result_manifest IS NULL) = (result_digest IS NULL) "
            "AND (result_manifest IS NULL) = (published_at IS NULL) "
            "AND (state = 'failed') = (failure_code IS NOT NULL)",
            name="chk_screening_batches_outcome",
        ),
        CheckConstraint(
            "expected_record_revision IS NULL "
            "OR (expected_record_revision >= 0 AND expected_context_revision >= 0)",
            name="chk_screening_batches_revisions",
        ),
        CheckConstraint(
            "jsonb_typeof(mapping) = 'object' AND octet_length(mapping::text) <= 65536 "
            "AND (result_manifest IS NULL OR (jsonb_typeof(result_manifest) = 'object' "
            "AND octet_length(result_manifest::text) <= 1048576)) "
            "AND (failure_detail IS NULL OR (failure_code IS NOT NULL "
            "AND jsonb_typeof(failure_detail) = 'object' "
            "AND octet_length(failure_detail::text) <= 4096))",
            name="chk_screening_batches_documents",
        ),
        CheckConstraint(
            "principal_type IN ('user','service')", name="chk_screening_batches_principal"
        ),
        CheckConstraint(INITIATING_AUTHORITY_CHECK, name="chk_screening_batches_authority"),
        ForeignKeyConstraint(
            ["experiment_id", "workspace_id"],
            ["experiments.id", "experiments.workspace_id"],
            name="screening_import_batches_experiment_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["uploaded_file_id", "workspace_id"],
            ["uploaded_files.id", "uploaded_files.workspace_id"],
            name="screening_import_batches_uploaded_file_id_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["receipt_id", "experiment_id", "workspace_id"],
            [
                "command_receipts.id",
                "command_receipts.experiment_id",
                "command_receipts.workspace_id",
            ],
            name="screening_import_batches_receipt_id_fkey",
            ondelete="NO ACTION",
            deferrable=True,
            initially="DEFERRED",
        ),
        Index("idx_screening_batches_experiment_created", "experiment_id", "created_at"),
        Index("idx_screening_batches_workspace_state", "workspace_id", "state", "created_at"),
        Index("idx_screening_batches_claim", "state", "available_at"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    experiment_id = Column(UUID(as_uuid=True), nullable=False)
    mode = Column(String(30), nullable=False)
    parser_version = Column(String(64), nullable=False)
    plate_format = Column(String(3), nullable=False)
    uploaded_file_id = Column(UUID(as_uuid=True), nullable=False)
    file_sha256 = Column(String(64), nullable=False)
    byte_length = Column(BigInteger, nullable=False)
    mapping = Column(JSONB, nullable=False)
    mapping_digest = Column(String(64), nullable=False)
    manifest_digest = Column(String(64), nullable=False)
    row_count = Column(Integer, nullable=False)
    mapped_metric_count = Column(Integer, nullable=False)
    problem_count = Column(Integer, nullable=False)
    state = Column(String(12), nullable=False, server_default=ScreeningImportState.PREVIEWED.value)
    principal_id = Column(UUID(as_uuid=True), nullable=False)
    principal_type = Column(String(10), nullable=False)
    actor_name = Column(String(255), nullable=False)
    credential_kind = Column(String(12), nullable=False)
    session_id = Column(UUID(as_uuid=True), nullable=True)
    credential_expires_at = Column(TIMESTAMP(timezone=True), nullable=True)
    api_key_fingerprint = Column(String(64), nullable=True)
    receipt_id = Column(UUID(as_uuid=True), nullable=True)
    expected_record_revision = Column(BigInteger, nullable=True)
    expected_context_revision = Column(BigInteger, nullable=True)
    result_manifest = Column(JSONB(none_as_null=True), nullable=True)
    result_digest = Column(String(64), nullable=True)
    failure_code = Column(String(40), nullable=True)
    failure_detail = Column(JSONB(none_as_null=True), nullable=True)
    control_revision = Column(BigInteger, nullable=False, server_default=text("0"))
    expires_at = Column(TIMESTAMP(timezone=True), nullable=False)
    available_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    committed_at = Column(TIMESTAMP(timezone=True), nullable=True)
    published_at = Column(TIMESTAMP(timezone=True), nullable=True)


class ScreeningImportItem(Base):
    """One source row: what it named, what it targets, and what it published.

    The batch composite key is carried into every foreign key, so an item can never
    describe a row of another batch's file or point at a target outside its own study
    and workspace. Published columns are written only by the single publishing
    transaction, and either all four are set or none is.

    Attributes:
        id: Item identity.
        workspace_id: Workspace shared by the batch and every target.
        batch_id: Owning batch.
        experiment_id: Study of the owning batch.
        mode: Owning batch's mode, tied to it by a composite foreign key.
        source_row_number: Physical line number in the retained file.
        plate_key: Declared plate identity the row named.
        well: Canonical well coordinate.
        well_source_text: Original well text before canonicalization.
        sample_code: Endpoint sample code a culture row declares.
        run_name: Optional execution name a culture row declares.
        sample_reference: Visible sample identifier a sample-assay row names.
        technical_replicate_id: Declared technical replicate of a sample-assay row.
        unit_id: Pre-existing empty planned culture unit this row binds.
        target_sample_id: Existing physical sample a sample-assay row measures.
        target_run_id: Existing run that owns that sample.
        original_cells: Full original cell text of the row, before normalization.
        observations: Normalized mapped metric values with their original text.
        source_time: Declared time interpretation of the row, or an empty object.
        published_run_id: Run the publication created or appended to.
        published_sample_id: Sample the publication created or appended to.
        published_acquisition_id: Acquisition the publication created.
        published_data_source_id: Source slice the publication created.
        created_at: Row normalization time.
    """

    __tablename__ = "screening_import_items"
    __table_args__ = (
        UniqueConstraint(
            "batch_id", "source_row_number", name="uq_screening_items_batch_row"
        ),
        UniqueConstraint("batch_id", "plate_key", "well", name="uq_screening_items_batch_well"),
        CheckConstraint(
            "source_row_number > 0 AND well ~ '%s'" % SCREENING_WELL_PATTERN,
            name="chk_screening_items_coordinates",
        ),
        CheckConstraint(
            "(mode = 'culture_endpoint:v1' AND unit_id IS NOT NULL AND sample_code IS NOT NULL "
            "AND sample_reference IS NULL AND technical_replicate_id IS NULL "
            "AND target_sample_id IS NULL AND target_run_id IS NULL) OR "
            "(mode = 'sample_assay:v1' AND unit_id IS NULL AND sample_code IS NULL "
            "AND run_name IS NULL AND sample_reference IS NOT NULL "
            "AND technical_replicate_id IS NOT NULL "
            "AND target_sample_id IS NOT NULL AND target_run_id IS NOT NULL)",
            name="chk_screening_items_mode_target",
        ),
        CheckConstraint(
            "(published_run_id IS NULL) = (published_sample_id IS NULL) "
            "AND (published_run_id IS NULL) = (published_acquisition_id IS NULL) "
            "AND (published_run_id IS NULL) = (published_data_source_id IS NULL)",
            name="chk_screening_items_publication_complete",
        ),
        CheckConstraint(
            "mode <> 'sample_assay:v1' OR published_run_id IS NULL "
            "OR (published_run_id = target_run_id AND published_sample_id = target_sample_id)",
            name="chk_screening_items_assay_reuses_target",
        ),
        CheckConstraint(
            "jsonb_typeof(original_cells) = 'object' "
            "AND octet_length(original_cells::text) <= 65536 "
            "AND jsonb_typeof(observations) = 'array' "
            "AND jsonb_array_length(observations) BETWEEN 1 AND 12 "
            "AND jsonb_typeof(source_time) = 'object'",
            name="chk_screening_items_documents",
        ),
        ForeignKeyConstraint(
            ["batch_id", "experiment_id", "workspace_id"],
            [
                "screening_import_batches.id",
                "screening_import_batches.experiment_id",
                "screening_import_batches.workspace_id",
            ],
            name="screening_import_items_batch_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["batch_id", "mode"],
            ["screening_import_batches.id", "screening_import_batches.mode"],
            name="screening_import_items_batch_mode_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["unit_id", "experiment_id", "workspace_id"],
            [
                "experiment_design_units.id",
                "experiment_design_units.experiment_id",
                "experiment_design_units.workspace_id",
            ],
            name="screening_import_items_unit_id_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["target_run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="screening_import_items_target_run_id_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["target_sample_id", "target_run_id"],
            ["samples.id", "samples.run_id"],
            name="screening_import_items_target_sample_id_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["published_run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="screening_import_items_published_run_id_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["published_sample_id", "published_run_id"],
            ["samples.id", "samples.run_id"],
            name="screening_import_items_published_sample_id_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["published_acquisition_id", "workspace_id", "published_run_id"],
            ["acquisitions.id", "acquisitions.workspace_id", "acquisitions.run_id"],
            name="screening_import_items_published_acquisition_id_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["published_data_source_id", "published_run_id", "workspace_id"],
            ["data_sources.id", "data_sources.run_id", "data_sources.workspace_id"],
            name="screening_import_items_published_data_source_id_fkey",
            ondelete="RESTRICT",
        ),
        Index(
            "uq_screening_items_published_replicate", "published_sample_id",
            "technical_replicate_id", unique=True,
            postgresql_where=text(
                "published_sample_id IS NOT NULL AND technical_replicate_id IS NOT NULL"
            ),
        ),
        Index("idx_screening_items_unit_id", "unit_id"),
        Index("idx_screening_items_target_sample_id", "target_sample_id"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    batch_id = Column(UUID(as_uuid=True), nullable=False)
    experiment_id = Column(UUID(as_uuid=True), nullable=False)
    mode = Column(String(30), nullable=False)
    source_row_number = Column(Integer, nullable=False)
    plate_key = Column(String(120), nullable=False)
    well = Column(String(3), nullable=False)
    well_source_text = Column(String(120), nullable=False)
    sample_code = Column(String(100), nullable=True)
    run_name = Column(String(255), nullable=True)
    sample_reference = Column(String(100), nullable=True)
    technical_replicate_id = Column(String(120), nullable=True)
    unit_id = Column(UUID(as_uuid=True), nullable=True)
    target_sample_id = Column(UUID(as_uuid=True), nullable=True)
    target_run_id = Column(UUID(as_uuid=True), nullable=True)
    original_cells = Column(JSONB, nullable=False)
    observations = Column(JSONB, nullable=False)
    source_time = Column(JSONB, nullable=False)
    published_run_id = Column(UUID(as_uuid=True), nullable=True)
    published_sample_id = Column(UUID(as_uuid=True), nullable=True)
    published_acquisition_id = Column(UUID(as_uuid=True), nullable=True)
    published_data_source_id = Column(UUID(as_uuid=True), nullable=True)
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class ScreeningImportAttempt(Base):
    """One fenced worker claim of an import batch.

    Identity, token and claim time are immutable. A stale attempt can never match the
    token the batch's publication fences on, so a recovered batch cannot accept a write
    from the worker it was recovered from.

    Attributes:
        id: Attempt identity.
        workspace_id: Workspace of the claimed batch.
        batch_id: Claimed batch.
        receipt_id: Admission receipt that owns this retry budget.
        attempt_number: Claim ordinal within the admission, from 1.
        token: Fence token the publishing statement matches.
        lease_owner: Worker identity holding the claim.
        claimed_at: Claim time.
        lease_expires_at: Instant after which another worker may recover the batch.
        heartbeat_at: Most recent independently committed lease renewal.
        released_at: Release time, once the outcome is known.
        outcome: Published, failed, or reclaimed after an expired lease.
        failure_code: Closed safe reason when the attempt failed.
    """

    __tablename__ = "screening_import_attempts"
    __table_args__ = (
        UniqueConstraint(
            "batch_id", "receipt_id", "attempt_number", name="uq_screening_attempts_batch_number"
        ),
        UniqueConstraint("token", name="uq_screening_attempts_token"),
        CheckConstraint(
            "attempt_number BETWEEN 1 AND 3", name="chk_screening_attempts_number"
        ),
        CheckConstraint(
            "(released_at IS NULL) = (outcome IS NULL) "
            "AND (outcome IS NULL OR outcome IN ('published','failed','reclaimed')) "
            "AND (failure_code IS NULL OR outcome = 'failed')",
            name="chk_screening_attempts_outcome",
        ),
        ForeignKeyConstraint(
            ["batch_id", "workspace_id"],
            ["screening_import_batches.id", "screening_import_batches.workspace_id"],
            name="screening_import_attempts_batch_id_fkey",
            ondelete="CASCADE",
        ),
        Index(
            "uq_screening_attempts_open",
            "batch_id",
            unique=True,
            postgresql_where=text("released_at IS NULL"),
        ),
        Index("idx_screening_attempts_lease", "lease_expires_at"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    batch_id = Column(UUID(as_uuid=True), nullable=False)
    receipt_id = Column(UUID(as_uuid=True), nullable=False)
    attempt_number = Column(Integer, nullable=False)
    token = Column(UUID(as_uuid=True), nullable=False)
    lease_owner = Column(String(255), nullable=False)
    claimed_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    lease_expires_at = Column(TIMESTAMP(timezone=True), nullable=False)
    heartbeat_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    released_at = Column(TIMESTAMP(timezone=True), nullable=True)
    outcome = Column(String(12), nullable=True)
    failure_code = Column(String(40), nullable=True)


class ReportExportState(StrEnum):
    """Lifecycle of one export request; ``succeeded`` and ``failed`` are terminal."""

    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class ReportExportFormat(StrEnum):
    """Output formats the export worker renders."""

    HTML = "html"
    PDF = "pdf"


REPORT_EXPORT_FILE_MAX_BYTES = 64 * 1024 * 1024
_REPORT_EXPORT_AUTHORITY = (
    "credential_kind IN ('session','api_key','development') "
    "AND (credential_kind <> 'session' OR (session_id IS NOT NULL "
    "AND credential_expires_at IS NOT NULL)) "
    "AND (credential_kind <> 'api_key' OR api_key_fingerprint ~ '^[0-9a-f]{64}$')"
)


class ReportExportRequest(Base):
    """One human command to render a frozen publication into an HTML or PDF file.

    The request pins the publication, the manifest hash it observed, the format and the
    renderer profile, plus the initiating credential identity without any secret. A
    database trigger freezes that identity, requires ``control_revision`` to advance and
    refuses any change once terminal. Success can only name a file of this request,
    which the composite foreign key enforces. The publication foreign key requires
    an immutable edition in the same workspace.

    Attributes:
        id: Request identity.
        workspace_id: Workspace of the publication.
        publication_id: Frozen publication being rendered.
        manifest_hash: SHA-256 of the canonical publication manifest at enqueue.
        format: HTML or PDF.
        renderer_profile: Deterministic output profile a compatible worker must serve.
        receipt_id: Command receipt that accepted the request.
        principal_id: Server-derived initiating identity.
        principal_type: Human or service identity discriminator.
        actor_name: Initiating display name.
        credential_kind: Session, API key or registered development authentication.
        session_id: Session family to recheck, when session-authenticated.
        credential_expires_at: Signed access expiry, rechecked before attachment.
        api_key_fingerprint: SHA-256 of the verifier, never the verifier itself.
        state: Queued, running, succeeded or failed.
        failure_code: Closed safe reason when failed.
        attempt_count: Attempts claimed so far, at most three.
        output_id: Immutable stored file on success.
        control_revision: Public counter advanced once per state change.
        created_at: Acceptance time.
        finished_at: Terminal time.
    """

    __tablename__ = "report_export_requests"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_report_export_requests_id_workspace"),
        CheckConstraint(
            vocabulary_check("state", ReportExportState), name="chk_report_export_requests_state"
        ),
        CheckConstraint(
            "(state IN ('succeeded','failed')) = (finished_at IS NOT NULL) "
            "AND (state = 'succeeded') = (output_id IS NOT NULL) "
            "AND (state = 'failed') = (failure_code IS NOT NULL) "
            "AND (state <> 'running' OR attempt_count > 0)",
            name="chk_report_export_requests_outcome",
        ),
        CheckConstraint(
            vocabulary_check("format", ReportExportFormat)
            + " AND renderer_profile IN ('publication-v1')"
            " AND manifest_hash ~ '^[0-9a-f]{64}$'"
            " AND attempt_count BETWEEN 0 AND 3 AND control_revision > 0",
            name="chk_report_export_requests_identity",
        ),
        CheckConstraint(
            "principal_type IN ('user','service')",
            name="chk_report_export_requests_principal",
        ),
        CheckConstraint(_REPORT_EXPORT_AUTHORITY, name="chk_report_export_requests_authority"),
        ForeignKeyConstraint(
            ["publication_id", "workspace_id"],
            ["report_publications.id", "report_publications.workspace_id"],
            name="report_export_requests_publication_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["receipt_id", "workspace_id"],
            ["command_receipts.id", "command_receipts.workspace_id"],
            name="report_export_requests_receipt_fkey",
            ondelete="RESTRICT",
            deferrable=True,
            initially="DEFERRED",
        ),
        ForeignKeyConstraint(
            ["output_id", "id", "workspace_id"],
            [
                "report_export_files.id",
                "report_export_files.request_id",
                "report_export_files.workspace_id",
            ],
            name="report_export_requests_output_fkey",
            use_alter=True,
            ondelete="RESTRICT",
            deferrable=True,
            initially="DEFERRED",
        ),
        Index(
            "idx_report_export_requests_queued",
            "renderer_profile",
            "created_at",
            postgresql_where=text("state = 'queued'"),
        ),
        Index("idx_report_export_requests_publication", "workspace_id", "publication_id"),
    )
    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    publication_id = Column(UUID(as_uuid=True), nullable=False)
    manifest_hash = Column(String(64), nullable=False)
    format = Column(String(4), nullable=False)
    renderer_profile = Column(String(32), nullable=False)
    receipt_id = Column(UUID(as_uuid=True), nullable=False)
    principal_id = Column(UUID(as_uuid=True), nullable=False)
    principal_type = Column(String(10), nullable=False)
    actor_name = Column(String(255), nullable=False)
    credential_kind = Column(String(12), nullable=False)
    session_id = Column(UUID(as_uuid=True), nullable=True)
    credential_expires_at = Column(TIMESTAMP(timezone=True), nullable=True)
    api_key_fingerprint = Column(String(64), nullable=True)
    state = Column(String(12), nullable=False, server_default=text("'queued'"))
    failure_code = Column(String(48), nullable=True)
    attempt_count = Column(SmallInteger, nullable=False, server_default=text("0"))
    output_id = Column(UUID(as_uuid=True), nullable=True)
    control_revision = Column(BigInteger, nullable=False, server_default=text("1"))
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    finished_at = Column(TIMESTAMP(timezone=True), nullable=True)


class ReportExportAttempt(Base):
    """One fenced claim of an export request by one worker process.

    Identity, token, host identity, the claiming build and the original absolute deadline
    are immutable. The render child is recorded by PID and kernel start ticks before it is
    allowed to start; ``released_at`` is only allowed once the attempt is finished and the
    whole render process tree is proven gone.

    Attributes:
        id: Attempt identity.
        workspace_id: Workspace of the request.
        request_id: Claimed request.
        attempt_number: Claim ordinal within the request, from 1.
        token: Fence token a stale attempt can never match.
        renderer_build: Digest of the worker image build that claimed the request.
        service_instance_id: Worker service instance that claimed the request.
        host_boot_id: Kernel boot identity of the claiming host.
        pid_namespace_inode: PID namespace of the claiming service.
        supervisor_pid: Claiming coordinator process.
        supervisor_start_ticks: Kernel start ticks of that coordinator, proving PID identity.
        child_pid: Render child process, once started.
        child_start_ticks: Kernel start ticks of that child, proving PID identity.
        claimed_at: Claim time.
        wall_deadline_at: Absolute render deadline, never renewed.
        lease_expires_at: Renewable heartbeat lease expiry.
        heartbeat_at: Last heartbeat.
        finished_at: When the attempt stopped doing work.
        terminal_reason: Closed reason the attempt ended.
        exit_confirmed_at: When the render tree's exit was verified.
        released_at: When the attempt's resources were proven released.
    """

    __tablename__ = "report_export_attempts"
    __table_args__ = (
        UniqueConstraint("token", name="uq_report_export_attempts_token"),
        UniqueConstraint("id", "request_id", name="uq_report_export_attempts_id_request"),
        UniqueConstraint(
            "request_id", "attempt_number", name="uq_report_export_attempts_number"
        ),
        CheckConstraint(
            "attempt_number BETWEEN 1 AND 3", name="chk_report_export_attempts_number"
        ),
        CheckConstraint(
            "claimed_at < wall_deadline_at AND lease_expires_at > claimed_at "
            "AND heartbeat_at >= claimed_at",
            name="chk_report_export_attempts_deadlines",
        ),
        CheckConstraint(
            "(child_pid IS NULL) = (child_start_ticks IS NULL) "
            "AND (child_pid IS NULL OR child_pid > 0) AND supervisor_pid > 0 "
            "AND supervisor_start_ticks >= 0 AND pid_namespace_inode > 0 "
            "AND renderer_build ~ '^[0-9a-f]{64}$'",
            name="chk_report_export_attempts_process",
        ),
        CheckConstraint(
            "(finished_at IS NULL) = (terminal_reason IS NULL) "
            "AND (exit_confirmed_at IS NULL OR finished_at IS NOT NULL) "
            "AND (released_at IS NULL OR (finished_at IS NOT NULL "
            "AND exit_confirmed_at IS NOT NULL))",
            name="chk_report_export_attempts_terminal",
        ),
        ForeignKeyConstraint(
            ["request_id", "workspace_id"],
            ["report_export_requests.id", "report_export_requests.workspace_id"],
            name="report_export_attempts_request_fkey",
            ondelete="RESTRICT",
        ),
        Index(
            "idx_report_export_attempts_live",
            "lease_expires_at",
            postgresql_where=text("finished_at IS NULL"),
        ),
    )
    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    request_id = Column(UUID(as_uuid=True), nullable=False)
    attempt_number = Column(SmallInteger, nullable=False)
    token = Column(UUID(as_uuid=True), nullable=False)
    renderer_build = Column(String(64), nullable=False)
    service_instance_id = Column(UUID(as_uuid=True), nullable=False)
    host_boot_id = Column(UUID(as_uuid=True), nullable=False)
    pid_namespace_inode = Column(BigInteger, nullable=False)
    supervisor_pid = Column(Integer, nullable=False)
    supervisor_start_ticks = Column(BigInteger, nullable=False)
    child_pid = Column(Integer, nullable=True)
    child_start_ticks = Column(BigInteger, nullable=True)
    claimed_at = Column(TIMESTAMP(timezone=True), nullable=False)
    wall_deadline_at = Column(TIMESTAMP(timezone=True), nullable=False)
    lease_expires_at = Column(TIMESTAMP(timezone=True), nullable=False)
    heartbeat_at = Column(TIMESTAMP(timezone=True), nullable=False)
    finished_at = Column(TIMESTAMP(timezone=True), nullable=True)
    terminal_reason = Column(String(40), nullable=True)
    exit_confirmed_at = Column(TIMESTAMP(timezone=True), nullable=True)
    released_at = Column(TIMESTAMP(timezone=True), nullable=True)


class ReportExportFile(Base):
    """The immutable bytes one successful attempt produced, served on every download.

    Storage is authoritative: a download returns these bytes, so a re-download is
    byte-identical. Triggers refuse every update, delete and truncate. The row names the
    publication and manifest it rendered and the digests of everything that produced it.

    Attributes:
        id: File identity.
        workspace_id: Workspace of the request.
        request_id: Request the file completes.
        attempt_id: Successful attempt that produced the bytes.
        publication_id: Frozen publication rendered.
        manifest_hash: SHA-256 of the canonical manifest rendered.
        format: HTML or PDF.
        renderer_profile: Deterministic output profile rendered under.
        renderer_build: Digest of the worker image build that rendered.
        media_type: Content type served on download.
        filename: Sanitized download filename.
        byte_length: Exact byte count, equal to the stored content length.
        sha256: SHA-256 of the exact stored bytes.
        content: The stored bytes.
        digests: Renderer, ECharts, browser, font, image and profile digests.
        created_at: Attachment time.
    """

    __tablename__ = "report_export_files"
    __table_args__ = (
        UniqueConstraint("attempt_id", name="uq_report_export_files_attempt"),
        UniqueConstraint(
            "id", "request_id", "workspace_id", name="uq_report_export_files_request"
        ),
        CheckConstraint(
            f"byte_length BETWEEN 1 AND {REPORT_EXPORT_FILE_MAX_BYTES} "
            "AND byte_length = octet_length(content) AND sha256 ~ '^[0-9a-f]{64}$' "
            "AND manifest_hash ~ '^[0-9a-f]{64}$' AND renderer_build ~ '^[0-9a-f]{64}$'",
            name="chk_report_export_files_bytes",
        ),
        CheckConstraint(
            vocabulary_check("format", ReportExportFormat)
            + " AND renderer_profile IN ('publication-v1')"
            " AND media_type IN ('text/html; charset=utf-8','application/pdf')"
            " AND filename ~ '^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$'",
            name="chk_report_export_files_identity",
        ),
        CheckConstraint(
            "jsonb_typeof(digests) = 'object' AND octet_length(digests::text) <= 4096",
            name="chk_report_export_files_digests",
        ),
        ForeignKeyConstraint(
            ["request_id", "workspace_id"],
            ["report_export_requests.id", "report_export_requests.workspace_id"],
            name="report_export_files_request_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["attempt_id", "request_id"],
            ["report_export_attempts.id", "report_export_attempts.request_id"],
            name="report_export_files_attempt_fkey",
            ondelete="RESTRICT",
        ),
    )
    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    request_id = Column(UUID(as_uuid=True), nullable=False)
    attempt_id = Column(UUID(as_uuid=True), nullable=False)
    publication_id = Column(UUID(as_uuid=True), nullable=False)
    manifest_hash = Column(String(64), nullable=False)
    format = Column(String(4), nullable=False)
    renderer_profile = Column(String(32), nullable=False)
    renderer_build = Column(String(64), nullable=False)
    media_type = Column(String(64), nullable=False)
    filename = Column(String(128), nullable=False)
    byte_length = Column(Integer, nullable=False)
    sha256 = Column(String(64), nullable=False)
    content = Column(LargeBinary, nullable=False)
    digests = Column(JSONB, nullable=False)
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class ReportExportWorker(Base):
    """Heartbeat of one export worker instance and the profile and build it serves.

    Export commands are accepted only while a worker with a fresh heartbeat serves the
    requested profile; a worker registers only after it has proven its browser sandbox
    and network isolation on this host.

    Attributes:
        service_instance_id: Worker instance identity.
        renderer_profile: Deterministic output profile served.
        renderer_build: Digest of the image build serving it.
        host_boot_id: Kernel boot identity of the host.
        pid_namespace_inode: PID namespace of the worker.
        pid: Coordinator process.
        sandbox: Browser sandbox layer the worker proved at start.
        started_at: Registration time.
        heartbeat_at: Last heartbeat.
    """

    __tablename__ = "report_export_workers"
    __table_args__ = (
        CheckConstraint(
            "renderer_profile IN ('publication-v1') AND renderer_build ~ '^[0-9a-f]{64}$' "
            "AND heartbeat_at >= started_at AND pid > 0 AND pid_namespace_inode > 0",
            name="chk_report_export_workers_identity",
        ),
        Index("idx_report_export_workers_profile", "renderer_profile", "heartbeat_at"),
    )
    service_instance_id = Column(UUID(as_uuid=True), primary_key=True)
    renderer_profile = Column(String(32), nullable=False)
    renderer_build = Column(String(64), nullable=False)
    host_boot_id = Column(UUID(as_uuid=True), nullable=False)
    pid_namespace_inode = Column(BigInteger, nullable=False)
    pid = Column(Integer, nullable=False)
    sandbox = Column(String(32), nullable=False)
    started_at = Column(TIMESTAMP(timezone=True), nullable=False)
    heartbeat_at = Column(TIMESTAMP(timezone=True), nullable=False)


REPORT_ITEM_LIMIT = 24
REPORT_CHART_PANEL_LIMIT = 24
REPORT_RETAINED_POINT_LIMIT = 96_000
REPORT_MANIFEST_BYTES = 24 * 1024 * 1024
REPORT_LAYOUT_BYTES = 4 * 1024
REPORT_RENDERER_PROFILE = "publication-v1"
_REPORT_PUBLISHER = (
    "principal_type = 'user' AND ("
    "(credential_kind = 'session' AND session_id IS NOT NULL "
    "AND credential_expires_at IS NOT NULL AND api_key_fingerprint IS NULL) OR "
    "(credential_kind = 'development' AND session_id IS NULL "
    "AND credential_expires_at IS NULL AND api_key_fingerprint IS NULL))"
)


class ReportPublication(Base):
    """One immutable edition of a document board, frozen at a single transaction.

    The edition names the board it was published from and the revision the publisher
    asserted, and carries the complete frozen manifest: every item's payload, hashes,
    dependencies, narrative, captions and layout, the cohort and source evidence, the
    publisher's acknowledgements and the renderer profile. Later refreshes, renames,
    curation, template edits or renderer upgrades leave it unchanged; a new edition is
    a new row. Database triggers refuse UPDATE, DELETE and TRUNCATE, and a check
    constraint admits only a human publisher. The board foreign key waits for the
    boards revision.

    Attributes:
        id: Publication identity.
        workspace_id: Workspace owning the board and every pinned artifact.
        board_id: Board this edition was published from.
        board_revision: Board revision the publisher asserted with ``If-Match``.
        edition_number: Monotone edition ordinal within the board, from 1.
        title: Board title frozen into this edition.
        mode: Always ``document``; grid boards are not publishable.
        item_count: Number of ordered item pins.
        chart_panel_count: Number of timeseries items, bounded by the panel limit.
        retained_point_count: Sum of retained series points across every item.
        catalogue_epoch: Scientific catalogue epoch fenced at publication.
        manifest: Complete frozen manifest, validated against ``PublicationManifest``.
        manifest_bytes: Exact canonical byte length of the manifest.
        manifest_hash: SHA-256 of the canonical manifest, computed by the backend.
        renderer_profile: Deterministic export profile the edition targets.
        acknowledged_narrative: Publisher reviewed every narrative and citation.
        acknowledged_sources: Publisher reviewed source and quality evidence.
        acknowledged_warnings: Publisher reviewed every captured warning.
        acknowledged_pins: Publisher reviewed the exact pinned evidence.
        principal_id: Server-derived publishing identity.
        principal_type: Always ``user``; a service identity cannot publish.
        actor_name: Publisher display name.
        credential_kind: Session or registered development authentication.
        session_id: Session family, when session-authenticated.
        credential_expires_at: Signed access expiry frozen at publication.
        api_key_fingerprint: Always null; kept for the shared authority shape.
        receipt_id: Command receipt that admitted the publication.
        published_at: Publication instant read from the database clock.
        publishing_transaction_id: Server-owned transaction identity.
        created_at: Insertion time inside the command transaction.
    """

    __tablename__ = "report_publications"
    __table_args__ = (
        ForeignKeyConstraint(
            ["board_id", "workspace_id"],
            ["boards.id", "boards.workspace_id"],
            name="report_publications_board_fkey",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("id", "workspace_id", name="uq_report_publications_id_workspace"),
        UniqueConstraint("board_id", "edition_number", name="uq_report_publications_edition"),
        CheckConstraint(
            "mode = 'document' AND board_revision > 0 AND edition_number > 0 "
            "AND length(title) BETWEEN 1 AND 200 AND catalogue_epoch >= 0",
            name="chk_report_publications_identity",
        ),
        CheckConstraint(
            f"item_count BETWEEN 1 AND {REPORT_ITEM_LIMIT} "
            f"AND chart_panel_count BETWEEN 0 AND {REPORT_CHART_PANEL_LIMIT} "
            f"AND retained_point_count BETWEEN 0 AND {REPORT_RETAINED_POINT_LIMIT}",
            name="chk_report_publications_budget",
        ),
        CheckConstraint(
            "jsonb_typeof(manifest) = 'object' "
            f"AND manifest_bytes BETWEEN 1 AND {REPORT_MANIFEST_BYTES} "
            f"AND octet_length(manifest::text) <= {REPORT_MANIFEST_BYTES} "
            "AND manifest_hash ~ '^[0-9a-f]{64}$' AND renderer_profile = 'publication-v1'",
            name="chk_report_publications_manifest",
        ),
        CheckConstraint(
            "acknowledged_narrative AND acknowledged_sources "
            "AND acknowledged_warnings AND acknowledged_pins",
            name="chk_report_publications_acknowledged",
        ),
        CheckConstraint(_REPORT_PUBLISHER, name="chk_report_publications_publisher"),
        ForeignKeyConstraint(
            ["receipt_id", "workspace_id"],
            ["command_receipts.id", "command_receipts.workspace_id"],
            name="report_publications_receipt_fkey",
            ondelete="RESTRICT",
            deferrable=True,
            initially="DEFERRED",
        ),
        Index("idx_report_publications_workspace", "workspace_id", "published_at", "id"),
        Index("idx_report_publications_board", "board_id", "published_at"),
    )
    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    board_id = Column(UUID(as_uuid=True), nullable=False)
    board_revision = Column(BigInteger, nullable=False)
    edition_number = Column(Integer, nullable=False)
    title = Column(String(200), nullable=False)
    mode = Column(String(10), nullable=False)
    item_count = Column(Integer, nullable=False)
    chart_panel_count = Column(Integer, nullable=False)
    retained_point_count = Column(BigInteger, nullable=False)
    catalogue_epoch = Column(BigInteger, nullable=False)
    manifest = Column(JSONB, nullable=False)
    manifest_bytes = Column(Integer, nullable=False)
    manifest_hash = Column(String(64), nullable=False)
    renderer_profile = Column(String(32), nullable=False)
    acknowledged_narrative = Column(Boolean, nullable=False)
    acknowledged_sources = Column(Boolean, nullable=False)
    acknowledged_warnings = Column(Boolean, nullable=False)
    acknowledged_pins = Column(Boolean, nullable=False)
    principal_id = Column(UUID(as_uuid=True), nullable=False)
    principal_type = Column(String(10), nullable=False)
    actor_name = Column(String(255), nullable=False)
    credential_kind = Column(String(12), nullable=False)
    session_id = Column(UUID(as_uuid=True), nullable=True)
    credential_expires_at = Column(TIMESTAMP(timezone=True), nullable=True)
    api_key_fingerprint = Column(String(64), nullable=True)
    receipt_id = Column(UUID(as_uuid=True), nullable=False)
    published_at = Column(TIMESTAMP(timezone=True), nullable=False)
    publishing_transaction_id = Column(
        BigInteger, nullable=False, server_default=text("txid_current()")
    )
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class ReportPublicationItem(Base):
    """One ordered item pin of a publication: exact artifact, version and evidence.

    The pin reaches the artifact graph through the materialization's own composite
    key, so it can never name evidence of another artifact or definition, and its
    input manifest is the frozen dependency set the edition's coherence was checked
    against. Database triggers refuse UPDATE, DELETE and TRUNCATE.

    Attributes:
        publication_id: Edition owning the ordered pin set.
        ordinal: Zero-based position within the edition.
        workspace_id: Shared workspace owner of the edition and the pinned evidence.
        item_key: Stable board item key, unique within the edition.
        artifact_id: Pinned artifact identity.
        version_id: Pinned definition, which was the artifact's head at publication.
        materialization_id: Pinned evidence, which belongs to that version.
        input_manifest_id: Frozen input identity of the pinned evidence.
        kind: Kind of the pinned artifact, enforced relationally.
        definition_hash: Definition digest frozen at publication.
        payload_hash: Payload digest frozen at publication.
        presentation_hash: Presentation digest frozen at publication.
        input_vector_hash: Input-vector digest frozen at publication.
        payload_bytes: Canonical byte length of the pinned payload.
        retained_point_count: Retained series points this item contributes.
        caption: Caption frozen with the item.
        layout: Bounded placement frozen with the item.
    """

    __tablename__ = "report_publication_items"
    __table_args__ = (
        UniqueConstraint("publication_id", "item_key", name="uq_report_items_key"),
        UniqueConstraint(
            "publication_id", "item_key", "materialization_id", name="uq_report_items_key_evidence"
        ),
        CheckConstraint(
            f"ordinal BETWEEN 0 AND {REPORT_ITEM_LIMIT - 1} "
            "AND item_key ~ '^[a-z0-9][a-z0-9_-]{0,63}$' "
            f"AND {vocabulary_check('kind', ArtifactKind)} "
            "AND (caption IS NULL OR length(caption) BETWEEN 1 AND 500)",
            name="chk_report_items_identity",
        ),
        CheckConstraint(
            "definition_hash ~ '^[0-9a-f]{64}$' AND payload_hash ~ '^[0-9a-f]{64}$' "
            "AND presentation_hash ~ '^[0-9a-f]{64}$' AND input_vector_hash ~ '^[0-9a-f]{64}$' "
            "AND payload_bytes > 0 AND retained_point_count >= 0",
            name="chk_report_items_evidence",
        ),
        CheckConstraint(
            "jsonb_typeof(layout) = 'object' "
            f"AND octet_length(layout::text) <= {REPORT_LAYOUT_BYTES}",
            name="chk_report_items_layout",
        ),
        ForeignKeyConstraint(
            ["publication_id", "workspace_id"],
            ["report_publications.id", "report_publications.workspace_id"],
            name="report_items_publication_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["artifact_id", "workspace_id", "kind"],
            ["artifacts.id", "artifacts.workspace_id", "artifacts.kind"],
            name="report_items_artifact_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["materialization_id", "version_id", "artifact_id", "workspace_id"],
            [
                "artifact_materializations.id",
                "artifact_materializations.version_id",
                "artifact_materializations.artifact_id",
                "artifact_materializations.workspace_id",
            ],
            name="report_items_materialization_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["input_manifest_id", "workspace_id"],
            ["artifact_input_manifests.id", "artifact_input_manifests.workspace_id"],
            name="report_items_manifest_fkey",
            ondelete="RESTRICT",
        ),
    )
    publication_id = Column(UUID(as_uuid=True), primary_key=True)
    ordinal = Column(Integer, primary_key=True)
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    item_key = Column(String(64), nullable=False)
    artifact_id = Column(UUID(as_uuid=True), nullable=False)
    version_id = Column(UUID(as_uuid=True), nullable=False)
    materialization_id = Column(UUID(as_uuid=True), nullable=False)
    input_manifest_id = Column(UUID(as_uuid=True), nullable=False)
    kind = Column(String(24), nullable=False)
    definition_hash = Column(String(64), nullable=False)
    payload_hash = Column(String(64), nullable=False)
    presentation_hash = Column(String(64), nullable=False)
    input_vector_hash = Column(String(64), nullable=False)
    payload_bytes = Column(Integer, nullable=False)
    retained_point_count = Column(BigInteger, nullable=False)
    caption = Column(String(500), nullable=True)
    layout = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))


class ReportPublicationCitation(Base):
    """One narrative citation pin of a publication, frozen to same-edition evidence.

    A citation names the narrative item it belongs to, the evidence item it cites and
    the exact materialization that item pinned in this edition; the composite foreign
    key to the item pins makes any other materialization unrepresentable. Database
    triggers refuse UPDATE, DELETE and TRUNCATE.

    Attributes:
        publication_id: Edition owning the citation.
        narrative_item_key: Item key of the narrative that carries the citation.
        ordinal: Zero-based position within that narrative's citation list.
        workspace_id: Shared workspace owner of the edition and the cited evidence.
        evidence_item_key: Item key of the cited evidence within the same edition.
        cited_artifact_id: Artifact of the cited evidence.
        cited_version_id: Definition of the cited evidence.
        cited_materialization_id: Exact cited materialization, equal to the item pin.
        cited_payload_hash: Payload digest the author wrote against.
        label: Author's label for the citation.
    """

    __tablename__ = "report_publication_citations"
    __table_args__ = (
        CheckConstraint(
            "ordinal BETWEEN 0 AND 255 AND cited_payload_hash ~ '^[0-9a-f]{64}$' "
            "AND narrative_item_key <> evidence_item_key",
            name="chk_report_citations_identity",
        ),
        ForeignKeyConstraint(
            ["publication_id", "narrative_item_key"],
            ["report_publication_items.publication_id", "report_publication_items.item_key"],
            name="report_citations_narrative_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["publication_id", "evidence_item_key", "cited_materialization_id"],
            [
                "report_publication_items.publication_id",
                "report_publication_items.item_key",
                "report_publication_items.materialization_id",
            ],
            name="report_citations_evidence_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["cited_materialization_id", "cited_version_id", "cited_artifact_id", "workspace_id"],
            [
                "artifact_materializations.id",
                "artifact_materializations.version_id",
                "artifact_materializations.artifact_id",
                "artifact_materializations.workspace_id",
            ],
            name="report_citations_pin_fkey",
            ondelete="RESTRICT",
        ),
    )
    publication_id = Column(UUID(as_uuid=True), primary_key=True)
    narrative_item_key = Column(String(64), primary_key=True)
    ordinal = Column(SmallInteger, primary_key=True)
    workspace_id = Column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    evidence_item_key = Column(String(64), nullable=False)
    cited_artifact_id = Column(UUID(as_uuid=True), nullable=False)
    cited_version_id = Column(UUID(as_uuid=True), nullable=False)
    cited_materialization_id = Column(UUID(as_uuid=True), nullable=False)
    cited_payload_hash = Column(String(64), nullable=False)
    label = Column(String(120), nullable=True)
