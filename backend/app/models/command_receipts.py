"""Command receipts: the idempotent record of each committed command and its parents."""

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    SmallInteger,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY, TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import text

from app.kernel.system_identity import SYSTEM_PRINCIPAL_ID, SYSTEM_REFRESH_OPERATION
from app.models.base import Base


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
        delegated_credential_id: Same-workspace delegated credential the principal acted
            through; null when a session or service key ran the command.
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
            "id",
            "experiment_id",
            "workspace_id",
            name="uq_command_receipts_id_experiment_workspace",
        ),
        UniqueConstraint("id", "workspace_id", name="uq_command_receipts_id_workspace"),
        CheckConstraint(
            "principal_type IN ('user', 'service')", name="chk_command_receipts_principal_type"
        ),
        CheckConstraint(
            f"(principal_id = '{SYSTEM_PRINCIPAL_ID}') = "
            f"(operation = '{SYSTEM_REFRESH_OPERATION}') "
            f"AND (principal_id <> '{SYSTEM_PRINCIPAL_ID}' OR principal_type = 'service')",
            name="chk_command_receipts_system_scope",
        ),
        CheckConstraint("status_code BETWEEN 200 AND 299", name="chk_command_receipts_status_code"),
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
        ForeignKeyConstraint(
            ["delegated_credential_id", "workspace_id"],
            ["delegated_credentials.id", "delegated_credentials.workspace_id"],
            name="command_receipts_delegated_credential_id_fkey",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "delegated_credential_id IS NULL OR principal_type = 'user'",
            name="chk_command_receipts_delegated_principal",
        ),
        Index(
            "idx_command_receipts_delegated_credential",
            "delegated_credential_id",
            postgresql_where=text("delegated_credential_id IS NOT NULL"),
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
    delegated_credential_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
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
