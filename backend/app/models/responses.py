"""Response definitions, prepared results and fenced scientific execution control models."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import (
    ARRAY,
    JSONB,
    TIMESTAMP,
    UUID,
)
from sqlalchemy.sql import text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.payload_limits import SCIENTIFIC_PAYLOAD_BYTES
from app.core.response_job_status import (
    RESPONSE_ATTEMPT_REASONS,
    RESPONSE_JOB,
    ResponseFailureCode,
    ResponseJobState,
)
from app.core.state_machine import guard_state_column
from app.models.base import Base
from app.models.core import vocabulary_check


class ResponseObjective(StrEnum):
    """Presentation and eligibility context of a response; never a numerical method."""

    DESCRIPTIVE = "descriptive"
    MAXIMIZE = "maximize"
    MINIMIZE = "minimize"
    TARGET = "target"
    WITHIN_RANGE = "within_range"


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

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    plan: Mapped[Any] = mapped_column(JSONB, nullable=False)
    plan_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    catalogue_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    catalogue_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False)
    reviewer: Mapped[str] = mapped_column(String(255), nullable=False)
    reviewed_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    operator_actor: Mapped[str] = mapped_column(String(255), nullable=False)
    audit_log_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    registered_at: Mapped[datetime] = mapped_column(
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

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=False)
    registration_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("pilot_catalogue_registrations.id", ondelete="RESTRICT"),
        nullable=True,
    )
    control_revision: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("0")
    )
    changed_at: Mapped[datetime] = mapped_column(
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

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    experiment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    objective: Mapped[str] = mapped_column(String(20), nullable=False)
    target_value: Mapped[Decimal | None] = mapped_column(Numeric, nullable=True)
    range_low: Mapped[Decimal | None] = mapped_column(Numeric, nullable=True)
    range_high: Mapped[Decimal | None] = mapped_column(Numeric, nullable=True)
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    retired_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updated_at: Mapped[datetime] = mapped_column(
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

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    experiment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    response_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    spec: Mapped[Any] = mapped_column(JSONB, nullable=False)
    spec_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    method: Mapped[str] = mapped_column(String(30), nullable=False)
    metric_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("measurement_types.id", ondelete="RESTRICT"),
        nullable=False,
    )
    output_unit_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("units.id", ondelete="RESTRICT"), nullable=True
    )
    output_dimensionless: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    change_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class ScientificWorkspaceControl(Base):
    """Lazily created per-workspace row that serializes scientific admission and claims.

    Attributes:
        workspace_id: Workspace whose queue, active-slot and preparation counts it guards.
        created_at: Time the row was first needed.
    """

    __tablename__ = "scientific_workspace_control"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), primary_key=True
    )
    created_at: Mapped[datetime] = mapped_column(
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

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    principal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    token: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    admitted_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    expires_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)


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
            f"AND payload_bytes > 0 AND payload_bytes <= {SCIENTIFIC_PAYLOAD_BYTES} "
            f"AND octet_length(payload::text) <= {SCIENTIFIC_PAYLOAD_BYTES})) "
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

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    admission_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    principal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    principal_type: Mapped[str] = mapped_column(String(10), nullable=False)
    actor_name: Mapped[str] = mapped_column(String(255), nullable=False)
    credential_kind: Mapped[str] = mapped_column(String(12), nullable=False)
    session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    credential_expires_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    api_key_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    experiment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    token: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    request: Mapped[Any] = mapped_column(JSONB, nullable=False)
    request_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    spec_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    plan_registration_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("pilot_catalogue_registrations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    deadline_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    claimed_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    service_instance_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    host_boot_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    pid_namespace_inode: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    supervisor_pid: Mapped[int | None] = mapped_column(Integer, nullable=True)
    supervisor_start_ticks: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    child_pid: Mapped[int | None] = mapped_column(Integer, nullable=True)
    child_start_ticks: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    backend_pid: Mapped[int | None] = mapped_column(Integer, nullable=True)
    backend_start: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    backend_application_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    cancel_requested_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    terminal_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    payload: Mapped[Any | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    payload_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    exit_confirmed_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    released_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)


class ResponseJobBatch(Base):
    """Immutable record of one all-or-nothing explicit recompute admission.

    Attributes:
        id: Batch identity named by the reference-only 202 receipt.
        workspace_id: Workspace of the experiment.
        experiment_id: Study whose responses were requested.
        receipt_id: Command receipt committed with the batch.
        run_ids: Ordered unique selected run identities.
        spec_version_ids: Ordered unique selected active spec version identities.
        job_count: Number of newly admitted jobs.
        admission_kind: Explicit recompute or dependency-deduplicated refresh.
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
            "AND admission_kind IN ('recompute', 'refresh') "
            "AND job_count BETWEEN 0 AND 6144 "
            "AND job_count <= cardinality(run_ids) * cardinality(spec_version_ids)",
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

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    experiment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    receipt_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    run_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), nullable=False)
    spec_version_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(UUID(as_uuid=True)), nullable=False
    )
    job_count: Mapped[int] = mapped_column(Integer, nullable=False)
    admission_kind: Mapped[str] = mapped_column(
        String(12), nullable=False, server_default=text("'recompute'")
    )
    expected_record_revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    expected_context_revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    principal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    actor_name: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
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
        resolver_implementation_digest: Resolver implementation, absent on legacy jobs.
        run_data_revision: Run revision pinned at admission, absent on legacy jobs.
        catalogue_epoch: Catalogue generation pinned at admission, absent on legacy jobs.
        dependency_digest: Complete numerical dependency identity, absent on legacy jobs.
        admission_order: Durable sequence allocated under the workspace admission lock.
        plan_registration_id: Active pilot plan registration at admission.
        plan_digest: Digest of that plan.
        principal_id: Server-derived initiating identity.
        principal_type: Human or service identity discriminator.
        actor_name: Initiating display name.
        credential_kind: Session, API key, or registered development authentication.
        session_id: Session family to recheck, when session-authenticated.
        credential_expires_at: Signed expiry; publication rechecks it for a delegation
            and the live family for a session.
        api_key_fingerprint: SHA-256 of the verifier, never the verifier itself.
        state: ``ResponseJobState``.
        failure_code: ``ResponseFailureCode`` when failed.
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
            "state <> 'queued' OR cancel_requested_at IS NULL",
            name="chk_response_jobs_queued_uncancelled",
        ),
        CheckConstraint(
            vocabulary_check("failure_code", ResponseFailureCode),
            name="chk_response_jobs_failure_code",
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
        Index("idx_response_jobs_dependency", "workspace_id", "experiment_id",
              "dependency_digest", "admission_order"),
        CheckConstraint(
            "admission_order > 0 AND ((dependency_digest IS NULL "
            "AND resolver_implementation_digest IS NULL AND run_data_revision IS NULL "
            "AND catalogue_epoch IS NULL) OR (dependency_digest IS NOT NULL "
            "AND dependency_digest ~ '^[0-9a-f]{64}$' "
            "AND resolver_implementation_digest IS NOT NULL "
            "AND resolver_implementation_digest ~ '^[0-9a-f]{64}$' "
            "AND run_data_revision IS NOT NULL AND run_data_revision >= 0 "
            "AND catalogue_epoch IS NOT NULL AND catalogue_epoch >= 0))",
            name="chk_response_jobs_dependencies",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    experiment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    batch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    response_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    spec_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    resolver_implementation_digest: Mapped[str | None] = mapped_column(String(64), nullable=True)
    run_data_revision: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    catalogue_epoch: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    dependency_digest: Mapped[str | None] = mapped_column(String(64), nullable=True)
    admission_order: Mapped[int] = mapped_column(
        BigInteger, nullable=False,
        server_default=text("nextval('response_job_admission_order_seq'::regclass)"),
    )
    method: Mapped[str] = mapped_column(String(30), nullable=False)
    implementation_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    plan_registration_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    plan_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    principal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    principal_type: Mapped[str] = mapped_column(String(10), nullable=False)
    actor_name: Mapped[str] = mapped_column(String(255), nullable=False)
    credential_kind: Mapped[str] = mapped_column(String(12), nullable=False)
    session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    credential_expires_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    api_key_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    state: Mapped[str] = mapped_column(
        String(12), nullable=False, server_default=ResponseJobState.QUEUED.value
    )
    failure_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    failure_detail: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    analysis_run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    analysis_result_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    control_revision: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("0")
    )
    cancel_requested_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    finished_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)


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
        terminal_reason: ``published`` or the ``ResponseFailureCode`` the attempt ended with.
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
        CheckConstraint(
            vocabulary_check("terminal_reason", RESPONSE_ATTEMPT_REASONS),
            name="chk_response_job_attempts_reason",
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

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    token: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    service_instance_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    host_boot_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    pid_namespace_inode: Mapped[int] = mapped_column(BigInteger, nullable=False)
    supervisor_pid: Mapped[int] = mapped_column(Integer, nullable=False)
    supervisor_start_ticks: Mapped[int] = mapped_column(BigInteger, nullable=False)
    child_pid: Mapped[int | None] = mapped_column(Integer, nullable=True)
    child_start_ticks: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    claimed_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    sql_deadline_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    wall_deadline_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    lease_expires_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    heartbeat_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    cancel_requested_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    backend_pid: Mapped[int | None] = mapped_column(Integer, nullable=True)
    backend_start: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    backend_application_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    terminal_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    exit_confirmed_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    released_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)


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

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    experiment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    response_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    spec_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    spec_version: Mapped[int] = mapped_column(Integer, nullable=False)
    analysis_run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    analysis_result_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    input_manifest_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    method: Mapped[str] = mapped_column(String(30), nullable=False)
    implementation_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    run_data_revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    catalogue_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False)
    plan_registration_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    plan_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    published_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


guard_state_column(ResponseJob.state, RESPONSE_JOB)
