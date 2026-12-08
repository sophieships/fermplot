"""Response definitions, prepared results and fenced scientific execution control models."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import (
    ARRAY,
    DOUBLE_PRECISION,
    JSONB,
    TIMESTAMP,
    UUID,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import text

from app.core.payload_limits import SCIENTIFIC_PAYLOAD_BYTES
from app.core.response_objective import ResponseObjective
from app.kernel.system_identity import SYSTEM_PRINCIPAL_ID
from app.models.base import Base
from app.models.core import vocabulary_check
from app.schemas.scientific_specs import MethodName

RecomputeState = Literal["settled", "sweeping", "blocked"]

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
        plan_digest: SHA-256 of the canonical plan, unique within a catalog epoch.
        catalogue_digest: Digest of the catalogue content the plan was validated against.
        catalogue_epoch: Shared catalogue epoch read last during validation.
        approved_catalogue: Digest and row hashes of the plan's approved catalogue scope.
        reviewer: Reviewer named in the plan.
        reviewed_at: Review instant named in the plan.
        operator_actor: Operator identity that registered the plan.
        audit_log_id: Strict global audit row committed with the registration.
        registered_at: Database registration time.
    """

    __tablename__ = "pilot_catalogue_registrations"
    __table_args__ = (
        UniqueConstraint(
            "plan_digest", "catalogue_epoch", name="uq_pilot_catalogue_registrations_plan_epoch"
        ),
        CheckConstraint(
            "plan_digest ~ '^[0-9a-f]{64}$' AND catalogue_digest ~ '^[0-9a-f]{64}$'",
            name="chk_pilot_catalogue_registrations_digests",
        ),
        CheckConstraint(
            "jsonb_typeof(plan) = 'object' AND octet_length(plan::text) <= 1048576",
            name="chk_pilot_catalogue_registrations_plan",
        ),
        CheckConstraint("catalogue_epoch >= 0", name="chk_pilot_catalogue_registrations_epoch"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    plan: Mapped[Any] = mapped_column(JSONB, nullable=False)
    plan_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    catalogue_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    catalogue_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False)
    approved_catalogue: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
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
        CheckConstraint("control_revision >= 0", name="chk_active_pilot_catalogue_plan_revision"),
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


class SystemRecomputeState(Base):
    """The generations and per-workspace progress reported by the worker."""

    __tablename__ = "system_recompute_state"
    __table_args__ = (
        CheckConstraint("id = 1", name="chk_system_recompute_singleton"),
        CheckConstraint(
            "status IN ('settled', 'sweeping', 'blocked')", name="chk_system_recompute_status"
        ),
        CheckConstraint(
            "(status = 'blocked') = (blocked_reason IS NOT NULL)",
            name="chk_system_recompute_blocked_reason",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    swept_generation: Mapped[dict[str, object] | None] = mapped_column(JSONB(none_as_null=True))
    sweeping_generation: Mapped[dict[str, object] | None] = mapped_column(JSONB(none_as_null=True))
    status: Mapped[RecomputeState] = mapped_column(Text)
    blocked_reason: Mapped[str | None] = mapped_column(Text)
    progress: Mapped[dict[str, dict[str, int]]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb")
    )
    started_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=text("CURRENT_TIMESTAMP")
    )
    checked_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    settled_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))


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
        analysis_scale: ``raw`` or ``log``, the scale its effects are fitted on; set at creation.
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
        UniqueConstraint(
            "id",
            "experiment_id",
            "workspace_id",
            "analysis_scale",
            name="uq_response_definition_scope_scale",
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
        CheckConstraint(
            "analysis_scale IN ('raw', 'log')",
            name="chk_experiment_response_definitions_analysis_scale",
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
    analysis_scale: Mapped[Literal["raw", "log"]] = mapped_column(
        Text, nullable=False, server_default=text("'raw'")
    )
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
    """Immutable effective scientific specification of a response at one version.

    Jobs and current result pointers pin the version they used. A database trigger
    refuses updates; the experiment cascade is the only deletion path.

    Attributes:
        id: Primary key UUID.
        workspace_id: Workspace of the experiment.
        experiment_id: Owning experiment.
        response_id: Stable response identity.
        version: Version number within the response, from 1.
        spec: Canonical effective specification JSON.
        choices: Origins of the effective specification choices, when recorded.
        spec_digest: SHA-256 of the canonical spec JSON.
        method: Method name copied from the spec calculation.
        metric_id: The scalar specification's metric. Balance specs pin inputs separately.
        output_unit_id: Catalog unit for the output identity, when available.
        output_dimensionless: Whether the output identity is explicitly dimensionless.
        change_id: Authored change that created this version.
        created_at: Timestamp of creation.
    """

    __tablename__ = "experiment_response_spec_versions"
    __table_args__ = (
        UniqueConstraint(
            "response_id", "version", name="uq_experiment_response_spec_versions_version"
        ),
        UniqueConstraint("id", "workspace_id", name="uq_response_spec_version_workspace"),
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
            "(output_unit_id IS NULL) = output_dimensionless "
            "OR (spec->>'schema_version' IS NOT DISTINCT FROM '2' AND NOT output_dimensionless "
            "AND (spec #>> '{calculation,method}' IN ("
            "'growth_rate_on_amounts:v1', 'specific_rate:v1', 'mean_specific_rate:v1')) IS TRUE)",
            name="chk_experiment_response_spec_versions_output_identity",
        ),
        CheckConstraint(
            "metric_id IS NOT NULL OR spec->>'schema_version' IS NOT DISTINCT FROM '2'",
            name="chk_response_spec_version_metric",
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
    choices: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB(none_as_null=True))
    spec_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    method: Mapped[MethodName] = mapped_column(String(30), nullable=False)
    metric_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("measurement_types.id", ondelete="RESTRICT")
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


class PreviewJob(Base):
    """The subject row of one preview job: an unsaved response spec evaluated for one run.

    The job row holds the state, the claim, the registered backend and the initiating
    credential. This row holds the request and the bounded ephemeral output, which the
    route releases once and then clears. ``fermplot_guard_response_preview`` keeps every
    other column fixed and lets the payload be stored only while the job is running.

    Attributes:
        id: Identity of the preview and of its job.
        workspace_id: Workspace whose data the evaluation may read.
        experiment_id: Study the request named.
        run_id: The single explicitly selected run.
        request: The accepted request body, read once by the job's body.
        request_digest: Canonical digest of the accepted request body.
        spec_digest: Canonical digest of the effective specification.
        plan_registration_id: Trusted catalogue plan pinned at admission.
        deadline_at: The caller's absolute deadline, from admission; never renewed.
        payload: Bounded ephemeral preview output, cleared once released to its caller.
        payload_bytes: Serialised length of that payload.
    """

    __tablename__ = "response_previews"
    __table_args__ = (
        CheckConstraint(
            "request_digest ~ '^[0-9a-f]{64}$' AND spec_digest ~ '^[0-9a-f]{64}$'",
            name="chk_response_previews_digests",
        ),
        CheckConstraint(
            "jsonb_typeof(request) = 'object' AND octet_length(request::text) <= 65536",
            name="chk_response_previews_request",
        ),
        CheckConstraint(
            "(payload IS NULL) = (payload_bytes IS NULL) "
            "AND (payload IS NULL OR (jsonb_typeof(payload) = 'object' "
            f"AND payload_bytes > 0 AND payload_bytes <= {SCIENTIFIC_PAYLOAD_BYTES} "
            f"AND octet_length(payload::text) <= {SCIENTIFIC_PAYLOAD_BYTES}))",
            name="chk_response_previews_payload",
        ),
        ForeignKeyConstraint(
            ["id", "workspace_id"],
            ["jobs.id", "jobs.workspace_id"],
            name="response_previews_job_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["experiment_id", "workspace_id"],
            ["experiments.id", "experiments.workspace_id"],
            name="response_previews_experiment_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="response_previews_run_id_fkey",
            ondelete="NO ACTION",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    experiment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    request: Mapped[Any] = mapped_column(JSONB, nullable=False)
    request_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    spec_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    plan_registration_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("pilot_catalogue_registrations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    deadline_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    payload: Mapped[Any | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    payload_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)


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
        admission_kind: Explicit recompute, human refresh, or system refresh.
        expected_record_revision: Experiment record revision the requester named.
        expected_context_revision: Experiment context revision at admission.
        principal_id: Requesting principal.
        actor_name: Requesting display name.
        created_at: Admission time.
    """

    __tablename__ = "response_job_batches"
    __table_args__ = (
        UniqueConstraint(
            "id",
            "experiment_id",
            "workspace_id",
            name="uq_response_job_batches_id_experiment_workspace",
        ),
        CheckConstraint(
            "cardinality(run_ids) BETWEEN 1 AND 512 "
            "AND cardinality(spec_version_ids) BETWEEN 1 AND 12 "
            "AND admission_kind IN ('recompute', 'refresh', 'system') "
            "AND job_count BETWEEN 0 AND 6144 "
            "AND job_count <= cardinality(run_ids) * cardinality(spec_version_ids)",
            name="chk_response_job_batches_selection",
        ),
        CheckConstraint(
            f"(admission_kind = 'system') = (principal_id = '{SYSTEM_PRINCIPAL_ID}')",
            name="chk_response_job_batches_system_principal",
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
    """What one response job computes: one response version for one run.

    The row is the subject of the ``jobs`` row with the same id, which holds the job's
    state, attempts, outcome, cancellation and initiating authority. A database trigger
    keeps the row immutable except for its result, which is written once, in the
    transaction that ends the job ``succeeded``.

    Attributes:
        id: Job identity, shared with its ``jobs`` row.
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
        plan_registration_id: Active pilot plan registration at admission.
        plan_digest: Digest of that plan.
        analysis_run_id: Immutable scientific execution on success.
        analysis_result_id: Its single result on success.
        created_at: Admission time.
    """

    __tablename__ = "response_jobs"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_response_jobs_id_workspace"),
        UniqueConstraint(
            "id",
            "workspace_id",
            "experiment_id",
            "response_id",
            "run_id",
            "analysis_result_id",
            name="uq_response_jobs_cell_result",
        ),
        UniqueConstraint("batch_id", "run_id", "spec_version_id", name="uq_response_jobs_pair"),
        CheckConstraint(
            "(analysis_run_id IS NULL) = (analysis_result_id IS NULL)",
            name="chk_response_jobs_result",
        ),
        CheckConstraint(
            "request_hash ~ '^[0-9a-f]{64}$' AND implementation_digest ~ '^[0-9a-f]{64}$' "
            "AND plan_digest ~ '^[0-9a-f]{64}$'",
            name="chk_response_jobs_digests",
        ),
        CheckConstraint(
            "(dependency_digest IS NULL "
            "AND resolver_implementation_digest IS NULL AND run_data_revision IS NULL "
            "AND catalogue_epoch IS NULL) OR (dependency_digest IS NOT NULL "
            "AND dependency_digest ~ '^[0-9a-f]{64}$' "
            "AND resolver_implementation_digest IS NOT NULL "
            "AND resolver_implementation_digest ~ '^[0-9a-f]{64}$' "
            "AND run_data_revision IS NOT NULL AND run_data_revision >= 0 "
            "AND catalogue_epoch IS NOT NULL AND catalogue_epoch >= 0)",
            name="chk_response_jobs_dependencies",
        ),
        ForeignKeyConstraint(
            ["id", "workspace_id"],
            ["jobs.id", "jobs.workspace_id"],
            name="response_jobs_job_fkey",
        ),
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
        Index("idx_response_jobs_experiment_created", "experiment_id", "created_at"),
        Index("idx_response_jobs_batch", "batch_id"),
        Index("idx_response_jobs_dependency", "workspace_id", "experiment_id", "dependency_digest"),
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
    method: Mapped[str] = mapped_column(String(30), nullable=False)
    implementation_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    plan_registration_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    plan_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    analysis_run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    analysis_result_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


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


class ExperimentResponseValueChange(Base):
    """Before and after evidence for one change to a published response cell.

    Attributes:
        id: Insertion order of the change.
        workspace_id: Workspace that owns the experiment.
        experiment_id: Experiment that owns the cell.
        response_id: Response that defines the cell.
        run_id: Run the cell describes.
        previous_job_id: Job that published the previous value.
        previous_result_id: Retained result of that job.
        new_job_id: Job that published the new value.
        new_result_id: Retained result of that job.
        previous_outcome: Outcome before the move.
        previous_value: Scalar before the move, when available.
        previous_reason: Reason for the previous non-value outcome.
        new_outcome: Outcome after the move.
        new_value: Scalar after the move, when available.
        new_reason: Reason for the new non-value outcome.
        causes: Changed categories of input pins.
        release: Image tag that published the change, when available.
        created_at: Publication transaction timestamp.
    """

    __tablename__ = "experiment_response_value_changes"
    __table_args__ = (
        ForeignKeyConstraint(
            ["experiment_id", "workspace_id"],
            ["experiments.id", "experiments.workspace_id"],
            name="response_value_changes_experiment_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="response_value_changes_run_fkey",
        ),
        *(
            ForeignKeyConstraint(
                [
                    f"{side}_job_id",
                    "workspace_id",
                    "experiment_id",
                    "response_id",
                    "run_id",
                    f"{side}_result_id",
                ],
                [
                    f"response_jobs.{column}"
                    for column in (
                        "id",
                        "workspace_id",
                        "experiment_id",
                        "response_id",
                        "run_id",
                        "analysis_result_id",
                    )
                ],
                name=f"response_value_changes_{side}_job_fkey",
                deferrable=True,
                initially="DEFERRED",
            )
            for side in ("previous", "new")
        ),
        CheckConstraint(
            "cardinality(causes) > 0 "
            "AND causes <@ ARRAY['release', 'catalogue', 'plan', 'data']::text[]",
            name="chk_response_value_changes_causes",
        ),
        Index("idx_response_value_changes_new_job", "new_job_id", unique=True),
        Index(
            "idx_response_value_changes_cell",
            "workspace_id",
            "experiment_id",
            "response_id",
            "run_id",
            text("id DESC"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    workspace_id: Mapped[uuid.UUID]
    experiment_id: Mapped[uuid.UUID]
    response_id: Mapped[uuid.UUID]
    run_id: Mapped[uuid.UUID]
    previous_job_id: Mapped[uuid.UUID]
    previous_result_id: Mapped[uuid.UUID]
    new_job_id: Mapped[uuid.UUID]
    new_result_id: Mapped[uuid.UUID]
    previous_outcome: Mapped[str] = mapped_column(Text)
    previous_value: Mapped[float | None] = mapped_column(DOUBLE_PRECISION)
    previous_reason: Mapped[str | None] = mapped_column(Text)
    new_outcome: Mapped[str] = mapped_column(Text)
    new_value: Mapped[float | None] = mapped_column(DOUBLE_PRECISION)
    new_reason: Mapped[str | None] = mapped_column(Text)
    causes: Mapped[list[str]] = mapped_column(ARRAY(Text))
    release: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=text("CURRENT_TIMESTAMP")
    )
