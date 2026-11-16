"""Reviewed lab file layouts a workspace keeps as source profiles with immutable revisions."""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal, get_args

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Computed,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import text

from app.models.base import Base

_HEX = "~ '^[0-9a-f]{64}$'"
LAYOUT_FINGERPRINT_CHECK = (
    "(layout_signature IS NULL) = (layout_fingerprint IS NULL) "
    "AND (layout_signature IS NULL OR jsonb_typeof(layout_signature) = 'object') "
    "AND (layout_fingerprint IS NULL "
    "OR layout_fingerprint ~ '^layout-v[0-9]+:[0-9a-f]{64}$')"
)


class SourceProfileRevisionState(StrEnum):
    """A revision is proposed, then approved or rejected once."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"


ChannelIgnoreReason = Literal["setpoint", "controller_output", "not_wanted"]
CHANNEL_IGNORE_REASONS: tuple[ChannelIgnoreReason, ...] = get_args(ChannelIgnoreReason)


class SourceProfile(Base):
    """A workspace's named profile of one lab file layout, revised and retired, never deleted.

    A database trigger refuses a delete, a change of identity, name or attribution, an
    update that does not advance ``record_revision`` by one, and any update once retired.

    Attributes:
        id: Profile identity.
        workspace_id: Owning workspace.
        name: Name, unique within the workspace.
        record_revision: The ``If-Match`` counter, advanced by every committed change.
        created_by: Audit actor name of the principal that created the profile.
        created_at: Creation time.
        retired_at: Retirement time; a retired profile takes no revision and no decision.
    """

    __tablename__ = "source_profiles"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_source_profiles_id_workspace"),
        UniqueConstraint("workspace_id", "name", name="uq_source_profiles_workspace_name"),
        CheckConstraint("record_revision > 0", name="chk_source_profiles_record_revision"),
        CheckConstraint("length(name) BETWEEN 1 AND 255", name="chk_source_profiles_name"),
        Index("idx_source_profiles_workspace_created", "workspace_id", "created_at", "id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    record_revision: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("1")
    )
    created_by: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    retired_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)


class SourceProfileRevision(Base):
    """One numbered revision of a profile: its body, its example file and its one decision.

    A database trigger refuses a delete and every update but the move from ``proposed``
    to ``approved`` or ``rejected`` that sets only the decision columns.

    Attributes:
        id: Revision identity, which an upload names to read its layout.
        workspace_id: Workspace owning the profile and the revision.
        profile_id: Profile this revision belongs to.
        revision_number: Number within the profile, from 1.
        body: Canonical JSON ``{"layout": <layout profile>}``, with ``"channels"``, the
            channel rules keyed by exact channel name, when it has any.
        body_digest: Database-generated hex SHA-256 of ``body``.
        state: ``proposed``, ``approved`` or ``rejected``.
        proposed_by: Audit actor name of the proposer.
        proposed_at: Proposal time.
        example_sha256: SHA-256 of the example file the revision was proposed with.
        example_timezone: IANA zone the example was previewed in, absent for none.
        preview_digest: Digest of the example's preview at proposal, absent when the
            layout could not be previewed at all.
        decided_by: Audit actor name of the approver or rejecter.
        decided_at: Decision time.
        approved_preview_digest: Digest of the preview the approver saw.
        layout_signature: The decode facts, header cells, units row and group row the
            layout read from the example, absent when the preview could not read it.
        layout_fingerprint: The versioned hash of ``layout_signature``.
    """

    __tablename__ = "source_profile_revisions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["profile_id", "workspace_id"],
            ["source_profiles.id", "source_profiles.workspace_id"],
            name="fk_source_profile_revisions_profile_owner",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("id", "workspace_id", name="uq_source_profile_revisions_id_workspace"),
        UniqueConstraint(
            "profile_id", "revision_number", name="uq_source_profile_revisions_number"
        ),
        CheckConstraint("revision_number > 0", name="chk_source_profile_revisions_number"),
        CheckConstraint(
            "jsonb_typeof(body::jsonb -> 'layout') = 'object'",
            name="chk_source_profile_revisions_body",
        ),
        CheckConstraint(
            f"example_sha256 {_HEX} AND (preview_digest IS NULL OR preview_digest {_HEX}) "
            f"AND (approved_preview_digest IS NULL OR approved_preview_digest {_HEX})",
            name="chk_source_profile_revisions_digests",
        ),
        CheckConstraint(
            "state IN ('proposed', 'approved', 'rejected') "
            "AND (state = 'proposed') = (decided_at IS NULL) "
            "AND (decided_at IS NULL) = (decided_by IS NULL) "
            "AND (state = 'approved') = (approved_preview_digest IS NOT NULL)",
            name="chk_source_profile_revisions_decision",
        ),
        CheckConstraint(
            LAYOUT_FINGERPRINT_CHECK, name="chk_source_profile_revisions_layout_fingerprint"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    profile_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    revision_number: Mapped[int] = mapped_column(Integer, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    body_digest: Mapped[str] = mapped_column(
        String(64),
        Computed("encode(digest(body, 'sha256'), 'hex')", persisted=True),
        nullable=False,
    )
    state: Mapped[str] = mapped_column(
        String(10), nullable=False, server_default=text("'proposed'")
    )
    proposed_by: Mapped[str] = mapped_column(String(255), nullable=False)
    proposed_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    example_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    example_timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    preview_digest: Mapped[str | None] = mapped_column(String(64), nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    approved_preview_digest: Mapped[str | None] = mapped_column(String(64), nullable=True)
    layout_signature: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    layout_fingerprint: Mapped[str | None] = mapped_column(Text, nullable=True)
