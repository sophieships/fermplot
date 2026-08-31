"""Core domain models for FermPlot bioprocess data management.

This module contains the main SQLAlchemy models that define the FermPlot database schema.
The schema is designed to handle bioprocess time-series data with flexible metadata support.

Key Features:
    * Time-series measurement storage with multiple value types
    * Flexible metadata using JSONB columns
    * Standardized units and measurement types
    * File lifecycle tracking
    * UUID-based primary keys for global uniqueness

Examples:
    Creating a measurement with metadata:

    >>> measurement = Measurement(
    ...     time_hours=24.5,
    ...     value_numeric=85.3,
    ...     measurement_metadata={
    ...         'variable_name': 'do_percent',
    ...         'variable_display_name': 'DO (%)',
    ...         'unit_symbol': '%'
    ...     }
    ... )
"""

from enum import StrEnum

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
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP, UUID
from sqlalchemy.orm import relationship, validates
from sqlalchemy.sql import text

from app.models.base import Base
from app.core.quality import validate_quality_value, validate_validation_flags


def no_infinity_check(column: str, *, nullable: bool) -> str:
    """Build the SQL that keeps an infinity out of a float8 measurement column.

    An infinity has no JSON representation, so one stored copy makes the run's
    data endpoint raise on every request, with no in-product repair (#649).

    NaN stays admissible. ``docs/contracts/fixtures/run-data-bounded-selection.json``
    locks it as a stored "no reading" marker that the selectors exclude before
    counting and bucketing, and PostgreSQL's float ordering makes ``NaN <>
    'Infinity'`` true, so these comparisons pass it through. No writer creates one:
    the parsers and the manual-entry schemas reject NaN outright.

    Args:
        column: Column name to constrain.
        nullable: True when the column admits NULL, which must stay allowed.

    Returns:
        A SQL boolean expression for a CHECK constraint.
    """
    bounded = f"{column} <> 'Infinity'::float8 AND {column} <> '-Infinity'::float8"
    return f"{column} IS NULL OR ({bounded})" if nullable else bounded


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
    ASSAY_RESULT = "assay_result"
    CURATION_ACTION = "curation_action"
    DATA_SOURCE = "data_source"
    DERIVED_METRIC = "derived_metric"
    INGESTION_JOB = "ingestion_job"
    MEASUREMENT = "measurement"
    METRIC = "metric"
    METRIC_QUALITY_RULES = "metric_quality_rules"
    METRIC_MAPPING = "metric_mapping"
    PROCESS_PHASE = "process_phase"
    RUN = "run"
    RUN_EVENT = "run_event"
    SAMPLE = "sample"
    UPLOAD = "upload"
    USER = "user"


class Unit(Base):
    """Measurement units with conversion factors and hierarchical relationships.

    Manages units of measurement for bioprocess data, including conversion factors
    for unit standardization and hierarchical relationships between related units.

    The units table supports:

    * **Unit standardization**: Common symbols (°C, %, g/L, hours)
    * **Unit conversion**: Conversion factors between related units
    * **Hierarchical units**: Base unit relationships (e.g., mL → L)
    * **Type categorization**: Group units by measurement type

    Attributes:
        id: Primary key UUID, auto-generated.
        symbol: Short unit symbol (e.g., '°C', '%', 'g/L'). Must be unique.
        name: Full unit name (e.g., 'degrees Celsius', 'percent', 'grams per liter').
        unit_type: Category of unit (e.g., 'temperature', 'concentration', 'time').
        conversion_factor: Multiplier applied before converting to the base unit.
        conversion_offset: Additive offset applied after the multiplier.
        base_unit_id: Reference to base unit for conversion (optional, self-referential).
        base_unit: Parent unit used as the canonical conversion target.
        derived_units: Child units that normalize through this unit.
        created_at: Timestamp of unit creation.
        updated_at: Timestamp of last unit modification.

    Examples:
        Creating a temperature unit:

        >>> celsius = Unit(
        ...     symbol='°C',
        ...     name='degrees Celsius',
        ...     unit_type='temperature'
        ... )

        Creating a derived unit with conversion:

        >>> fahrenheit = Unit(
        ...     symbol='°F',
        ...     name='degrees Fahrenheit',
        ...     unit_type='temperature',
        ...     conversion_factor=0.555556,
        ...     conversion_offset=-17.777778,
        ...     base_unit_id=celsius.id
        ... )
    """

    __tablename__ = "units"
    __table_args__ = (Index("idx_units_type", "unit_type"),)

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    symbol = Column(String(20), nullable=False, unique=True)
    name = Column(String(100), nullable=False)
    unit_type = Column(String(50), nullable=False)
    conversion_factor = Column(Numeric(15, 6), nullable=True)
    conversion_offset = Column(Numeric(15, 6), nullable=True)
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


class MeasurementType(Base):
    """Standardized measurement types for bioprocess data validation and organization.

    Defines the types of measurements that can be recorded, including their expected
    data types, units, validation ranges, and metadata schemas. This ensures consistent
    data collection and enables proper validation of measurement values.

    Common bioprocess measurement types:

    * **Process parameters**: dissolved_oxygen, ph, temperature, agitation_rate
    * **Biomass indicators**: optical_density, dry_cell_weight, viable_cell_count
    * **Substrate/Product**: glucose_concentration, product_titer, byproduct_levels
    * **Gas analysis**: oxygen_uptake_rate, carbon_dioxide_evolution_rate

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

    Examples:
        Creating a dissolved oxygen measurement type:

        >>> do_type = MeasurementType(
        ...     code='do_percent',
        ...     name='Dissolved Oxygen',
        ...     description='Percentage of dissolved oxygen saturation',
        ...     data_type='numeric',
        ...     valid_range_min=0.0,
        ...     valid_range_max=200.0,
        ...     metadata_schema={
        ...         'properties': {
        ...             'sensor_type': {'type': 'string'},
        ...             'calibration_date': {'type': 'string', 'format': 'date'}
        ...         }
        ...     }
        ... )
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
    """A sign-up request awaiting a platform administrator's decision.

    The public request form writes one of these; approving it creates the
    account (``user_id``) and records who decided. Declined and approved rows
    are kept, so a person may apply again and the history stays readable.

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
    """One browser session's refresh-token family, so a stolen token can be noticed.

    A refresh token carries this row's id (``sid``) and its own ``jti``. Every
    rotation replaces ``current_token_id``; a refresh that presents a ``jti``
    the family has already moved past is a replay — either the thief or the
    victim is holding a copy — and the whole family is revoked so neither side
    keeps a session. Access tokens stay stateless and short-lived; only the
    long-lived credential is tracked here.

    Attributes:
        id: Primary key UUID, generated by the application so it can be signed
            into the first refresh token before the row is flushed.
        user_id: The account the session belongs to; cascades on delete.
        current_token_id: ``jti`` of the refresh token most recently issued for
            this family — the one ``/auth/refresh`` rotates.
        previous_token_id: ``jti`` the family rotated away from most recently.
            Honoured for a short grace after ``last_rotated_at`` so two tabs
            that refreshed at the same moment are not read as a leak; NULL
            before the first rotation.
        created_at: When the session started (sign-in or invite acceptance).
        last_rotated_at: When the refresh token was last rotated.
        revoked_at: When the family was revoked; NULL while live.
        revoked_reason: Why — ``logout``, ``reuse_detected``,
            ``password_changed``, ``deactivated``; NULL while live.
        user_agent: The browser that started the session, for the operator.
        ip_address: The address that started the session, as the proxy
            reported it.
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


class MetricHierarchy(Base):
    """Parent-child relationships between metrics with priority ordering.

    Enables hierarchical organization of metrics (e.g., 'Biomass' contains
    'OD600', 'Dry Cell Weight', 'Viable Cell Count'). Used for grouping
    related metrics in the UI and for suggested metric combinations.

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
    """File upload tracking and metadata storage for bioprocess CSV files.

    Manages the lifecycle of uploaded CSV files containing bioprocess data, from
    initial upload through processing completion. Stores file metadata and processing
    status to enable file management and data traceability.

    File Processing Workflow:

    1. **Upload**: File uploaded with status='processing'
    2. **Parse**: CSV parsed and validated
    3. **Store**: Measurements extracted and stored in database
    4. **Complete**: Status updated to 'completed' or 'failed'

    The upload_metadata field stores flexible information about:

    * **Processing info**: Row counts, column mappings, parsing errors
    * **File characteristics**: Time ranges, variable names, data quality metrics
    * **User context**: Experiment metadata, batch information, processing notes

    Attributes:
        id: Primary key UUID, auto-generated.
        workspace_id: Required direct workspace owner.
        filename: Original filename of uploaded CSV.
        file_path: Durable on-disk path for the stored source file.
        file_size: Size of uploaded file in bytes.
        status: Processing status ('processing', 'completed', 'failed').
        upload_metadata: JSONB containing processing and context metadata.
        created_at: Timestamp of initial file upload.

    Examples:
        Creating an uploaded file record:

        >>> uploaded_file = UploadedFile(
        ...     filename='experiment_batch_01.csv',
        ...     file_size=1048576,
        ...     status='completed',
        ...     upload_metadata={
        ...         'total_rows': 2500,
        ...         'columns_detected': ['Time (h)', 'DO (%)', 'pH', 'OD 600'],
        ...         'time_ranges': {
        ...             'do_percent': [0.0, 96.5],
        ...             'ph': [0.0, 96.5]
        ...         },
        ...         'experiment_id': 'EXP-2024-001',
        ...         'processing_info': 'Successfully processed all measurements'
        ...     }
        ... )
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
    """Core time-series measurement data with flexible value types and rich metadata.

    The central table for storing all bioprocess measurement data. Designed to handle
    diverse measurement types (numeric, text, JSON, binary) with precise time tracking
    and extensive metadata support for data provenance and analysis.

    Key Design Features:

    * **Flexible Value Storage**: Four value columns support different data types
    * **Precise Time Tracking**: Float time_hours allows sub-minute precision
    * **Rich Metadata**: JSONB metadata stores variable names, units, processing info
    * **Quality Tracking**: Quality flags for data validation and filtering
    * **Efficient Indexing**: Strategic indexes for time-series queries

    Value Column Usage:

    * **value_numeric**: Standard numeric measurements (temperature, pH, concentrations)
    * **value_text**: Text-based measurements (observations, status indicators)
    * **value_json**: Structured data (complex analysis results, nested measurements)
    * **binary_data**: Binary data (images, spectral data, raw sensor output)

    Time Storage:

    The time_hours field stores time as hours since experiment start, allowing:

    * Sub-minute precision for high-frequency measurements
    * Easy time-based calculations and filtering
    * Consistent time representation across different sampling frequencies

    The locked quality vocabulary is defined in
    ``docs/contracts/measurement-rw.md`` and must stay aligned with the
    ingestion pipeline and database constraints.

    Attributes:
        id: Primary key UUID, auto-generated.
        workspace_id: Required direct workspace owner.
        file_id: Reference to source uploaded file (optional for manual entries).
        run_id: Reference to parent run (nullable for legacy data).
        measurement_type_id: Reference to measurement type definition.
        measurement_type_version: Metric definition version used to create the row.
        time_hours: Time point in hours since experiment start.
        ts_utc: Absolute timestamp in UTC (nullable for hours-only data).
        ts_raw: Original timestamp string from source.
        time_source: Source of time data (controller, historian, export, manual, unknown).
        timezone: IANA timezone for this measurement.
        unit_id: Reference to measurement unit (optional if specified in metadata).
        quality: Locked quality indicator (`good`, `suspect`, `bad`) per
            ``docs/contracts/measurement-rw.md``.
        measurement_metadata: JSONB containing variable names, units, processing info.
        value_numeric: Numeric measurement value (most common).
        value_text: Text-based measurement value.
        value_json: JSON/structured measurement value.
        binary_data: Binary measurement data.

    Examples:
        Creating a dissolved oxygen measurement:

        >>> measurement = Measurement(
        ...     time_hours=24.5,
        ...     value_numeric=85.3,
        ...     quality='good',
        ...     measurement_metadata={
        ...         'variable_name': 'do_percent',
        ...         'variable_display_name': 'DO (%)',
        ...         'unit_symbol': '%',
        ...         'sensor_id': 'DO_SENSOR_001',
        ...         'calibration_factor': 1.02
        ...     }
        ... )

        Creating a text observation:

        >>> observation = Measurement(
        ...     time_hours=48.0,
        ...     value_text='Culture appears healthy with normal color',
        ...     quality='good',
        ...     measurement_metadata={
        ...         'variable_name': 'visual_observation',
        ...         'observer': 'lab_technician_001',
        ...         'observation_type': 'visual_inspection'
        ...     }
        ... )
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
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id = Column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    file_id = Column(UUID(as_uuid=True), nullable=True)
    run_id = Column(UUID(as_uuid=True), nullable=True)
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
    """Ledger entry for curated measurement corrections.

    ``CurationAction`` records the intent, actor, affected curated measurements,
    before/after state, and reversal lineage for corrections executed through
    ``CorrectionService``. It does not replace the curated ``Measurement`` read
    surface; it journals changes made to that surface.

    Attributes:
        id: Primary key UUID.
        workspace_id: Required direct workspace owner.
        action_type: Correction action such as ``mark_invalid`` or ``edit_value``.
        status: Action lifecycle status (applied or reversed).
        actor: Human or service actor responsible for the action.
        reason: Required correction reason for executable actions.
        note: Optional deviation note or supporting context.
        affected_measurement_ids: JSON list of curated measurement IDs.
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
    """Scalar (non-timeseries) metrics at the run level.

    Stores single-value metrics that apply to an entire run rather than
    time-series data. Examples include: final titer, total yield, peak OD,
    run duration, or any calculated summary statistics.

    Unlike Measurement which has time_hours (NOT NULL), RunMetric stores
    values that don't have a specific time point.

    Attributes:
        id: Primary key UUID, auto-generated.
        run_id: Reference to the parent run this metric belongs to.
        measurement_type_id: Reference to the metric type definition.
        value_numeric: Numeric value (most common for scalar metrics).
        value_text: Text value for non-numeric scalars.
        value_json: Structured data for complex scalar results.
        run_metadata: JSONB for additional context about this metric value.
        created_at: Timestamp of metric creation.

    Examples:
        Recording final product titer:

        >>> final_titer = RunMetric(
        ...     run_id=run.id,
        ...     measurement_type_id=titer_type.id,
        ...     value_numeric=45.2,
        ...     run_metadata={
        ...         'measurement_method': 'HPLC',
        ...         'sample_time_hours': 96.0
        ...     }
        ... )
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

    Derived metrics cache run-scoped analysis outputs without replacing curated
    ``Measurement`` as the public time-series read surface.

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
    """Append-only audit log for security and compliance tracking.

    Records significant system events for all actions defined in AuditAction.
    Enforced append-only via DB role separation (fermplot_app cannot UPDATE/DELETE).
    row_hash and prev_hash are populated by a database trigger, not application code.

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
    """Global reservation for one replayable logical audit event.

    PostgreSQL cannot enforce a key-only unique index across the time partitions
    of ``audit_logs``. This non-partitioned append-only registry reserves the
    deterministic key in the same transaction as the corresponding audit row.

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


class Experiment(Base):
    """High-level container for related runs (optional grouping).

    Experiments provide organizational structure for multiple related runs,
    such as a DOE study or process optimization campaign.

    Attributes:
        id: Primary key UUID, auto-generated.
        workspace_id: Required direct workspace owner.
        name: Experiment name.
        description: Detailed description.
        objective: Scientific/engineering objective.
        status: Experiment status (active, archived).
        experiment_metadata: JSONB for flexible metadata.
        created_at: Timestamp of creation.
        updated_at: Timestamp of last modification.
    """

    __tablename__ = "experiments"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_experiments_id_workspace"),
        Index("idx_experiments_workspace_name", "workspace_id", "name"),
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


class Run(Base):
    """Central entity for a single bioprocess execution.

    Represents one fermentation or bioprocess run with its associated data.
    Runs can optionally belong to an Experiment for organizational grouping.

    Attributes:
        id: Primary key UUID, auto-generated.
        workspace_id: Required direct workspace owner.
        experiment_id: Optional reference to parent experiment.
        name: Run name/identifier.
        description: Run description.
        status: Run status (draft, running, completed, archived).
        timezone: IANA timezone for this run's data.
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
    timezone = Column(String(64), nullable=True)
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


class RunEvent(Base):
    """Time-stamped events within a run (inoculation, induction, harvest, etc.).

    Attributes:
        id: Primary key UUID, auto-generated.
        run_id: Reference to parent run.
        event_type: Type of event (inoculation, induction, feed_start, etc.).
        event_ts_utc: Event timestamp in UTC.
        event_ts_raw: Original timestamp string from source.
        time_source: Source of time data (controller, historian, export, manual).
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
    """Run interval anchored by events, timestamps, or relative time.

    Process phases describe scientifically meaningful intervals such as batch,
    feed, induction, production, and harvest. They are explicit user-defined
    records; the platform does not infer phases from measurements or events.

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
    """Which pipeline owns a data source's rows.

    Set from the upload's ``file_kind`` when the source is created and never
    changed: reinterpreting a source as the other kind would run a parser over a
    file it cannot read and strand the results the first parser wrote (#644).
    """

    TIMESERIES = "timeseries"
    ASSAY = "assay"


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
        Index(
            "ix_data_sources_run_checksum_interpretation",
            "run_id",
            "checksum",
            "interpretation_fingerprint",
            unique=True,
            postgresql_where=text("checksum IS NOT NULL"),
        ),
        UniqueConstraint("id", "workspace_id", name="uq_data_sources_id_workspace"),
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
        Index("idx_ingestion_jobs_claim", "status", "available_at", "created_at"),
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
    step_details = Column(JSONB, nullable=True)
    error_message = Column(Text, nullable=True)
    error_detail = Column(JSONB, nullable=True)
    job_attempt = Column(Integer, nullable=False, server_default="0")
    lease_owner = Column(String(255), nullable=True)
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
        row_index: Row position in the source CSV.
        column_name: Original CSV column header.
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
        measurement_type_id: Resolved measurement type.
        measurement_type_version: Metric definition version used to normalize the row.
        metric_mapping_id: Reference to the metric mapping used.
        time_hours: Time in hours (from raw).
        ts_utc: Absolute timestamp in UTC.
        ts_raw: Original timestamp string.
        time_source: Source of time data.
        timezone: IANA timezone.
        unit_id: Resolved unit.
        original_unit_id: Source unit captured before normalization.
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
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    raw_measurement_id = Column(
        UUID(as_uuid=True),
        ForeignKey("measurements_raw.id", ondelete="CASCADE"),
        nullable=False,
    )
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
    """Offline or at-line sample collected during a run.

    Samples represent physical aliquots or observations taken from a run before
    assay results are produced. They capture sample identity, time provenance,
    source metadata, and optional event or phase context without implying any
    automatic assay ingestion behavior.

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
        ingestion_job_id: Direct ingestion generation lineage for replay cleanup.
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


class AssayResult(Base):
    """Offline assay result linked to a sample and metric identity.

    Assay results store one measured output for a sample. They point at the
    canonical ``MeasurementType`` identity and the metric version used when the
    result was recorded. If a result is materialized into the curated
    ``Measurement`` read surface, ``measurement_id`` preserves that lineage.

    Attributes:
        id: Primary key UUID.
        sample_id: Reference to the source sample.
        run_id: Denormalized run reference for efficient run-scoped reads.
        data_source_id: Optional source import or file that supplied the result.
        measurement_type_id: Canonical metric identity.
        measurement_type_version: Metric definition version used for the result.
        unit_id: Optional unit identity.
        measurement_id: Optional curated measurement materialization.
        value_numeric: Numeric assay value.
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
    )

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    sample_id = Column(
        UUID(as_uuid=True), ForeignKey("samples.id", ondelete="CASCADE"), nullable=False
    )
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
    measurement_id = Column(
        UUID(as_uuid=True), ForeignKey("measurements.id", ondelete="SET NULL"), nullable=True
    )
    value_numeric = Column(Float, nullable=True)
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
