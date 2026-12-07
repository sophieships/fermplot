"""Retained storage accounting, upload destinations and immutable scientific input evidence."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import text

from app.core.payload_limits import SCIENTIFIC_PAYLOAD_BYTES
from app.models.base import Base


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
    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=False)
    volume_device: Mapped[int] = mapped_column(BigInteger, nullable=False)
    minimum_free_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    reserved_bytes: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("0")
    )
    measurement_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    configured_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")
    )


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
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), primary_key=True
    )
    retained_limit_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    accounted_bytes: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("0")
    )
    reserved_bytes: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("0")
    )
    measurement_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    configured_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")
    )


class ScientificStorageReservation(Base):
    """Persistent volume reservation retained across unknown writer failures.

    Attributes:
        id: Server-authored reservation identity.
        workspace_id: Workspace responsible for these bytes.
        request_id: Idempotent admission identity.
        attempt_id: Immutable attempt identity; an upload uses its request identity unless
            one writer admits the same target more than once.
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
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    attempt_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    purpose: Mapped[str] = mapped_column(String(10), nullable=False)
    byte_ceiling: Mapped[int] = mapped_column(BigInteger, nullable=False)
    remaining_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    state: Mapped[str] = mapped_column(String(10), nullable=False, server_default=text("'active'"))
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")
    )
    finished_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)


class UploadCleanupFailure(Base):
    """A path an upload writer failed to unlink, recorded on the reservation that charged it.

    The upload reconciler abandons the reservation only once every such path is gone, and
    refuses one that lies outside the writer's own paths.

    Attributes:
        reservation_id: The same-workspace upload reservation whose writer left the path.
        workspace_id: Owning workspace.
        path: Storage-root-relative POSIX path the unlink failed on.
    """

    __tablename__ = "upload_cleanup_failures"
    __table_args__ = (
        ForeignKeyConstraint(
            ["reservation_id", "workspace_id"],
            ["scientific_storage_reservations.id", "scientific_storage_reservations.workspace_id"],
            name="fk_upload_cleanup_failures_reservation_owner",
            ondelete="RESTRICT",
        ),
    )
    reservation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    path: Mapped[str] = mapped_column(Text, primary_key=True)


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
        credential_expires_at: Signed expiry; publication rechecks it for a delegation
            and the live family for a session.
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
                "command_receipt_experiments.receipt_id",
                "command_receipt_experiments.experiment_id",
                "command_receipt_experiments.workspace_id",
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

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    data_source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    experiment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    unit_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    receipt_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    expected_record_revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    principal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    principal_type: Mapped[str] = mapped_column(String(10), nullable=False)
    actor_name: Mapped[str] = mapped_column(String(255), nullable=False)
    credential_kind: Mapped[str] = mapped_column(String(12), nullable=False)
    session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    credential_expires_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    api_key_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )


class ScientificBlob(Base):
    """Immutable workspace-scoped file ledger charged before manifest publication.

    Attributes:
        id: Server-authored blob identity.
        workspace_id: Workspace owning these bytes.
        sha256: Digest of the stored chunk file's bytes.
        byte_length: Bounded physical file length.
        storage_key: Relative private content-addressed path.
        format_version: 1 when the file holds the canonical records, 2 when it holds them
            zlib-compressed.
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
            "byte_length > 0 AND byte_length <= 4194304 AND format_version IN (1, 2)",
            name="chk_scientific_blob_size",
        ),
        ForeignKeyConstraint(
            ["creating_reservation_id", "workspace_id"],
            ["scientific_storage_reservations.id", "scientific_storage_reservations.workspace_id"],
            name="scientific_blob_reservation_fkey",
            ondelete="RESTRICT",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    byte_length: Mapped[int] = mapped_column(BigInteger, nullable=False)
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    format_version: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    creating_reservation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")
    )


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
        UniqueConstraint("id", "workspace_id", "run_id", name="uq_scientific_manifest_run"),
        CheckConstraint(
            "schema_version IN (1, 2) AND root_sha256 ~ '^[0-9a-f]{64}$'",
            name="chk_scientific_manifest_version",
        ),
        CheckConstraint(
            "observed_count BETWEEN 0 AND 25000000 AND chunk_count BETWEEN 0 AND 512 AND "
            "chunk_bytes BETWEEN 0 AND 2147483648 AND source_count BETWEEN 0 AND 1024",
            name="chk_scientific_manifest_limits",
        ),
        CheckConstraint(
            "jsonb_typeof(context) = 'object' "
            f"AND octet_length(context::text) <= {SCIENTIFIC_PAYLOAD_BYTES}",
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
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    acquisition_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    schema_version: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    root_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    context: Mapped[Any] = mapped_column(JSONB, nullable=False)
    publishing_transaction_id: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("txid_current()")
    )
    observed_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_count: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")
    )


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
    manifest_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    ordinal: Mapped[int] = mapped_column(Integer, primary_key=True)
    blob_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    record_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    kind: Mapped[str] = mapped_column(String(12), nullable=False)
    byte_length: Mapped[int] = mapped_column(BigInteger, nullable=False)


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
    manifest_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    data_source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    uploaded_file_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    original_storage_key: Mapped[str] = mapped_column(Text, nullable=False)
    storage_key: Mapped[str] = mapped_column(Text, primary_key=True)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    byte_length: Mapped[int] = mapped_column(BigInteger, nullable=False)
    provenance_chunk_ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
