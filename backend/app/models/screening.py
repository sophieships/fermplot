"""Screening import batches, source rows and fenced publication attempts for reviewed plate data."""

from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP, UUID
from sqlalchemy.sql import text

from app.models.base import Base
from app.models.responses import INITIATING_AUTHORITY_CHECK
from app.models.core import vocabulary_check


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
        credential_expires_at: Signed expiry; publication rechecks it for a delegation
            and the live family for a session.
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
