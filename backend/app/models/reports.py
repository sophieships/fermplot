"""Report exports and immutable publications with their pinned artifact evidence and citations."""

from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    SmallInteger,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP, UUID
from sqlalchemy.sql import text

from app.models.base import Base
from app.models.artifacts import ArtifactKind
from app.models.core import vocabulary_check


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
        credential_expires_at: Signed expiry; attachment rechecks it for a delegation
            and the live family for a session.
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
