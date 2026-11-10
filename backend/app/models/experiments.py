"""Experiments, runs, planning records and command receipts defining study ownership and history."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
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
    JSONB,
    TIMESTAMP,
    UUID,
)
from sqlalchemy.sql import text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base
from app.core.experiment_status import EXPERIMENT_STATUS, ExperimentStatus
from app.core.run_status import RUN_STATUS, RunStatus
from app.core.state_machine import guard_state_column
from app.models.core import vocabulary_check


_EDITABLE_STATUSES = frozenset({ExperimentStatus.PLANNED, ExperimentStatus.ACTIVE})


def experiment_editable(status: str) -> bool:
    """Whether a study in this lifecycle state accepts design, membership and response edits."""
    return status in _EDITABLE_STATUSES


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

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    objective: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="active")
    legacy_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    experiment_type: Mapped[str] = mapped_column(
        String(30), nullable=False, server_default="unknown"
    )
    program: Mapped[str | None] = mapped_column(String(120), nullable=True)
    owner_membership_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    predecessor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    record_revision: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("0")
    )
    context_revision: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("0")
    )
    started_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    archived_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    archived_from_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    experiment_metadata: Mapped[Any | None] = mapped_column("metadata", JSONB, nullable=True)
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


class RunOriginKind(StrEnum):
    """How the absolute origin of a run was established."""

    DECLARED = "declared"
    DERIVED = "derived"


class Run(Base):
    """One fermentation or bioprocess run, optionally grouped under an Experiment.

    Attributes:
        id: Primary key UUID, auto-generated.
        workspace_id: Required direct workspace owner.
        experiment_id: Optional reference to parent experiment.
        name: Run name/identifier.
        description: Run description.
        status: Run status (draft, running, completed, archived).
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
        CheckConstraint(vocabulary_check("status", RunStatus), name="chk_runs_status"),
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

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    experiment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="draft")
    timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    origin_ts_utc: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    origin_kind: Mapped[str | None] = mapped_column(String(20), nullable=True)
    run_start_ts_utc: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    run_end_ts_utc: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    duration_hours: Mapped[float | None] = mapped_column(Float, nullable=True)
    run_metadata: Mapped[Any | None] = mapped_column("metadata", JSONB, nullable=True)
    data_revision: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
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


guard_state_column(Experiment.status, EXPERIMENT_STATUS)
guard_state_column(Run.status, RUN_STATUS)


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

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    principal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    principal_type: Mapped[str] = mapped_column(String(10), nullable=False)
    operation: Mapped[str] = mapped_column(String(60), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status_code: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    result_kind: Mapped[str] = mapped_column(String(30), nullable=False)
    result_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    result_record_revision: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    result_context_revision: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    experiment_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    result_experiment_ids: Mapped[list[uuid.UUID] | None] = mapped_column(
        ARRAY(UUID(as_uuid=True)), nullable=True
    )
    committed_at: Mapped[datetime] = mapped_column(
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

    receipt_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    experiment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    record_revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    context_revision: Mapped[int] = mapped_column(BigInteger, nullable=False)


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

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    experiment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    added_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    added_change_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    removed_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    removed_change_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)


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

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    experiment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    record_revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    context_revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    conclusion: Mapped[str] = mapped_column(Text, nullable=False)
    change_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    receipt_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    actor_name: Mapped[str] = mapped_column(String(255), nullable=False)
    actor_principal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    publishing_transaction_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    context_snapshot: Mapped[Any] = mapped_column(JSONB, nullable=False)
    response_manifest: Mapped[Any] = mapped_column(JSONB, nullable=False)
    digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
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
    snapshot_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    response_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    experiment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    spec_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    analysis_run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    analysis_result_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    input_manifest_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)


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
        audit_log_id: Audit row written in the same transaction.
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

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    experiment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    operation: Mapped[str] = mapped_column(String(60), nullable=False)
    actor_name: Mapped[str] = mapped_column(String(255), nullable=False)
    actor_principal_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    receipt_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    before_snapshot: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    after_snapshot: Mapped[Any] = mapped_column(JSONB, nullable=False)
    record_revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    context_revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    digest: Mapped[str] = mapped_column(String(64), nullable=False)
    audit_log_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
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

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    experiment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    current_run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    label: Mapped[str | None] = mapped_column(String(120), nullable=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    sample_role: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=SampleRole.UNCLASSIFIED.value
    )
    design_role: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=DesignRole.UNSPECIFIED.value
    )
    replicate_kind: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=ReplicateKind.UNSPECIFIED.value
    )
    block_label: Mapped[str | None] = mapped_column(String(120), nullable=True)
    replicate_group: Mapped[str | None] = mapped_column(String(120), nullable=True)
    placement: Mapped[str | None] = mapped_column(String(120), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    retired_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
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

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    experiment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    unit_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    bound_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    unbound_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    bound_change_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    unbound_change_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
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

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    experiment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    retired_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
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

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    experiment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    factor_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    unit_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("units.id", ondelete="RESTRICT"),
        nullable=True,
    )
    dimensionless: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    levels: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    change_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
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

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    experiment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    unit_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    factor_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    factor_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    value_numeric: Mapped[Decimal | None] = mapped_column(Numeric(), nullable=True)
    value_categorical: Mapped[str | None] = mapped_column(String(120), nullable=True)
    provenance: Mapped[str | None] = mapped_column(Text, nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    actor_name: Mapped[str] = mapped_column(String(255), nullable=False)
    actor_principal_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    change_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    superseded_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    superseded_by_change_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
