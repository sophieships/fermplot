"""Immutable report publications with their pinned artifact evidence and citations."""

import uuid
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    SmallInteger,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import text

from app.core.artifact_vocabulary import AttributionCredentialKind, AttributionPrincipalType
from app.models.artifacts import ArtifactKind
from app.models.base import Base
from app.models.core import vocabulary_check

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
        renderer_profile: Renderer profile the edition targets.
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
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    board_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    board_revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    edition_number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    mode: Mapped[Literal["document"]] = mapped_column(String(10), nullable=False)
    item_count: Mapped[int] = mapped_column(Integer, nullable=False)
    chart_panel_count: Mapped[int] = mapped_column(Integer, nullable=False)
    retained_point_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    catalogue_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False)
    manifest: Mapped[Any] = mapped_column(JSONB, nullable=False)
    manifest_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    manifest_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    renderer_profile: Mapped[str] = mapped_column(String(32), nullable=False)
    acknowledged_narrative: Mapped[bool] = mapped_column(Boolean, nullable=False)
    acknowledged_sources: Mapped[bool] = mapped_column(Boolean, nullable=False)
    acknowledged_warnings: Mapped[bool] = mapped_column(Boolean, nullable=False)
    acknowledged_pins: Mapped[bool] = mapped_column(Boolean, nullable=False)
    principal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    principal_type: Mapped[AttributionPrincipalType] = mapped_column(String(10), nullable=False)
    actor_name: Mapped[str] = mapped_column(String(255), nullable=False)
    credential_kind: Mapped[AttributionCredentialKind] = mapped_column(String(12), nullable=False)
    session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    credential_expires_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    api_key_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    receipt_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    published_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    publishing_transaction_id: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("txid_current()")
    )
    created_at: Mapped[datetime] = mapped_column(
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
    publication_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    ordinal: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    item_key: Mapped[str] = mapped_column(String(64), nullable=False)
    artifact_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    materialization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    input_manifest_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    definition_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    presentation_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    input_vector_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    retained_point_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    caption: Mapped[str | None] = mapped_column(String(500), nullable=True)
    layout: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))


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
    publication_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    narrative_item_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    ordinal: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    evidence_item_key: Mapped[str] = mapped_column(String(64), nullable=False)
    cited_artifact_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    cited_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    cited_materialization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    cited_payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    label: Mapped[str | None] = mapped_column(String(120), nullable=True)
