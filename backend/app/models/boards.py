"""Board arrangements, evidence bindings and citations over immutable artifact materializations."""

import uuid
from datetime import datetime
from enum import StrEnum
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
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import text

from app.core import board_limits
from app.core.artifact_vocabulary import (
    ArtifactKindName,
    AttributionCredentialKind,
    AttributionPrincipalType,
)
from app.models.artifacts import _ARTIFACT_AUTHORITY
from app.models.base import Base
from app.models.core import vocabulary_check


class BoardMode(StrEnum):
    """How a board arranges its items."""

    GRID = "grid"
    DOCUMENT = "document"


class BoardItemBinding(StrEnum):
    """Whether an item follows its artifact's head or one frozen materialization."""

    CURRENT = "current"
    PINNED = "pinned"


class BoardItemOrigin(StrEnum):
    """Where a board item's definition came from, retained after an explicit detach."""

    MANUAL = "manual"
    TEMPLATE = "template"
    DETACHED = "detached"


BOARD_LAYOUT_BYTES = 4 * 1024
BOARD_BINDINGS_BYTES = 16 * 1024
_BOARD_TEMPLATE_PROVENANCE = (
    "num_nulls(template_key, template_version, template_hash) IN (0, 3) "
    "AND (template_hash IS NULL OR template_hash ~ '^[0-9a-f]{64}$') "
    "AND (template_version IS NULL OR template_version > 0)"
)


class Board(Base):
    """Workspace-owned editable arrangement of saved artifacts and their narrative.

    A board holds identity, ordering, captions and citation pins; it never holds
    evidence. Its items name artifacts, so removing an item leaves the artifact, its
    versions and its dependency edges exactly as they were. A database trigger refuses
    deletion, freezes identity and attribution, requires ``record_revision`` to advance
    on every update and refuses any change once archived.

    Attributes:
        id: Board identity.
        workspace_id: Workspace owning the board and every item on it.
        title: Current display title.
        mode: ``grid`` or ``document`` arrangement.
        state: ``active`` or ``archived``; a board is archived, never deleted.
        record_revision: Precondition counter advanced once per committed change.
        item_count: Number of items currently placed on the board.
        template_key: Starter template that instantiated the board, when one did.
        template_version: Immutable version of that template.
        template_hash: SHA-256 of that template's canonical definition.
        template_bindings: Exact bindings the instantiation was given.
        principal_id: Server-derived creating identity.
        principal_type: Human or service identity discriminator.
        actor_name: Creating display name.
        credential_kind: Session, API key or registered development authentication.
        session_id: Session family, when session-authenticated.
        credential_expires_at: Signed access expiry frozen at creation.
        api_key_fingerprint: SHA-256 of the verifier, never the verifier itself.
        created_at: Creation time.
        archived_at: Archive time, set exactly when the state is archived.
    """

    __tablename__ = "boards"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_boards_id_workspace"),
        CheckConstraint(vocabulary_check("mode", BoardMode), name="chk_boards_mode"),
        CheckConstraint(
            "state IN ('active','archived') AND (state = 'archived') = (archived_at IS NOT NULL)",
            name="chk_boards_state",
        ),
        CheckConstraint(
            f"record_revision > 0 AND item_count BETWEEN 0 AND {board_limits.BOARD_ITEM_LIMIT}",
            name="chk_boards_counters",
        ),
        CheckConstraint("length(title) BETWEEN 1 AND 200", name="chk_boards_title"),
        CheckConstraint(
            _BOARD_TEMPLATE_PROVENANCE
            + " AND (template_key IS NULL) = (template_bindings IS NULL) "
            "AND (template_bindings IS NULL OR (jsonb_typeof(template_bindings) = 'object' "
            f"AND octet_length(template_bindings::text) <= {BOARD_BINDINGS_BYTES}))",
            name="chk_boards_template",
        ),
        CheckConstraint("principal_type IN ('user','service')", name="chk_boards_principal"),
        CheckConstraint(_ARTIFACT_AUTHORITY, name="chk_boards_authority"),
        Index(
            "idx_boards_workspace_active",
            "workspace_id",
            "created_at",
            "id",
            postgresql_where=text("state = 'active'"),
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    mode: Mapped[board_limits.BoardMode] = mapped_column(String(10), nullable=False)
    state: Mapped[board_limits.BoardState] = mapped_column(
        String(10), nullable=False, server_default=text("'active'")
    )
    record_revision: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("1")
    )
    item_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    template_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    template_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    template_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    template_bindings: Mapped[Any | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    principal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    principal_type: Mapped[AttributionPrincipalType] = mapped_column(String(10), nullable=False)
    actor_name: Mapped[str] = mapped_column(String(255), nullable=False)
    credential_kind: Mapped[AttributionCredentialKind] = mapped_column(String(12), nullable=False)
    session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    credential_expires_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    api_key_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    archived_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)


class BoardItem(Base):
    """One placed artifact: its stable key, position, binding and presentation.

    The composite foreign key to ``artifacts`` carries the kind, so an item's recorded
    kind can never disagree with the artifact it shows. A pinned item names both the
    version and the materialization, and its composite foreign key admits only a
    materialization of that artifact's own version. There is no board reference column,
    so a board cannot contain another board.

    Attributes:
        id: Item identity, reused while the item keeps its key.
        board_id: Board this item is placed on.
        workspace_id: Shared workspace owner of board, item and artifact.
        item_key: Stable key the narrative cites and the client reorders by.
        position: Ordinal within the board, from 1.
        artifact_id: Artifact this item shows.
        kind: Kind of that artifact, enforced relationally.
        binding: ``current`` follows the artifact head, ``pinned`` freezes one evidence.
        pinned_version_id: Definition the pinned evidence belongs to.
        pinned_materialization_id: Frozen evidence a pinned item shows.
        caption: Authored caption displayed with the item.
        layout: Bounded closed presentation placement for the board mode.
        origin: ``manual``, ``template`` or an explicitly detached template item.
        template_key: Starter template that generated the item, retained after detach.
        template_version: Immutable version of that template.
        template_hash: SHA-256 of that template's canonical definition.
        template_slot: Template item key this board item was generated from.
        principal_id: Server-derived authoring identity.
        principal_type: Human or service identity discriminator.
        actor_name: Authoring display name.
        credential_kind: Session, API key or registered development authentication.
        session_id: Session family, when session-authenticated.
        credential_expires_at: Signed access expiry frozen at authoring.
        api_key_fingerprint: SHA-256 of the verifier, never the verifier itself.
        created_at: Placement time.
    """

    __tablename__ = "board_items"
    __table_args__ = (
        UniqueConstraint("board_id", "item_key", name="uq_board_items_key"),
        UniqueConstraint(
            "board_id",
            "position",
            name="uq_board_items_position",
            deferrable=True,
            initially="DEFERRED",
        ),
        UniqueConstraint("board_id", "item_key", "artifact_id", name="uq_board_items_key_artifact"),
        UniqueConstraint(
            "id", "board_id", "workspace_id", "kind", name="uq_board_items_id_parent_kind"
        ),
        CheckConstraint(
            "item_key ~ '^[a-z0-9][a-z0-9_-]{0,63}$' "
            f"AND position BETWEEN 1 AND {board_limits.BOARD_ITEM_LIMIT} "
            "AND (caption IS NULL OR length(caption) BETWEEN 1 AND 500)",
            name="chk_board_items_identity",
        ),
        CheckConstraint(
            vocabulary_check("binding", BoardItemBinding)
            + " AND (binding = 'pinned') = (pinned_materialization_id IS NOT NULL) "
            "AND (pinned_materialization_id IS NULL) = (pinned_version_id IS NULL)",
            name="chk_board_items_binding",
        ),
        CheckConstraint(
            "jsonb_typeof(layout) = 'object' "
            f"AND octet_length(layout::text) <= {BOARD_LAYOUT_BYTES}",
            name="chk_board_items_layout",
        ),
        CheckConstraint(
            vocabulary_check("origin", BoardItemOrigin)
            + " AND (origin = 'manual') = (template_key IS NULL) "
            + " AND "
            + _BOARD_TEMPLATE_PROVENANCE
            + " AND (template_key IS NULL) = (template_slot IS NULL)",
            name="chk_board_items_origin",
        ),
        CheckConstraint("principal_type IN ('user','service')", name="chk_board_items_principal"),
        CheckConstraint(_ARTIFACT_AUTHORITY, name="chk_board_items_authority"),
        ForeignKeyConstraint(
            ["board_id", "workspace_id"],
            ["boards.id", "boards.workspace_id"],
            name="board_items_board_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["artifact_id", "workspace_id", "kind"],
            ["artifacts.id", "artifacts.workspace_id", "artifacts.kind"],
            name="board_items_artifact_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["pinned_materialization_id", "pinned_version_id", "artifact_id", "workspace_id"],
            [
                "artifact_materializations.id",
                "artifact_materializations.version_id",
                "artifact_materializations.artifact_id",
                "artifact_materializations.workspace_id",
            ],
            name="board_items_pinned_fkey",
            ondelete="RESTRICT",
        ),
        Index("idx_board_items_board_position", "board_id", "position"),
    )
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    board_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    item_key: Mapped[str] = mapped_column(String(64), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    artifact_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    kind: Mapped[ArtifactKindName] = mapped_column(String(24), nullable=False)
    binding: Mapped[board_limits.BoardItemBinding] = mapped_column(String(8), nullable=False)
    pinned_version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    pinned_materialization_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    caption: Mapped[str | None] = mapped_column(String(500), nullable=True)
    layout: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    origin: Mapped[board_limits.BoardItemOrigin] = mapped_column(String(10), nullable=False)
    template_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    template_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    template_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    template_slot: Mapped[str | None] = mapped_column(String(64), nullable=True)
    principal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    principal_type: Mapped[AttributionPrincipalType] = mapped_column(String(10), nullable=False)
    actor_name: Mapped[str] = mapped_column(String(255), nullable=False)
    credential_kind: Mapped[AttributionCredentialKind] = mapped_column(String(12), nullable=False)
    session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    credential_expires_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    api_key_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class BoardCitation(Base):
    """One narrative citation: a same-board evidence key and the exact evidence pinned.

    ``narrative_kind`` is fixed at ``markdown:v1`` and carried into the composite key to
    the citing item, so only a narrative item can hold citations. The evidence key and
    the cited artifact are one composite key into ``board_items``, so a citation can
    never name evidence that is not on this board, and the cited materialization's own
    composite key ties it to that item's artifact and version. Refreshing the cited
    artifact leaves this row untouched: rebinding is a new narrative version and a new
    board revision, never a silent move.

    Attributes:
        id: Citation identity.
        board_id: Board both the citing and the cited item belong to.
        workspace_id: Shared workspace owner of board, items and evidence.
        item_id: Narrative item that carries the citation.
        narrative_kind: Kind of the citing item, fixed at ``markdown:v1``.
        ordinal: Order of the citation within its narrative, from 0.
        evidence_item_key: Stable key of the cited item on this board.
        cited_artifact_id: Artifact that item shows.
        cited_version_id: Definition the cited evidence belongs to.
        cited_materialization_id: Exact frozen evidence the narrative was written against.
        cited_payload_hash: Payload digest of that evidence at authoring time.
        created_at: Authoring time of this pin.
    """

    __tablename__ = "board_citations"
    __table_args__ = (
        UniqueConstraint("item_id", "ordinal", name="uq_board_citations_ordinal"),
        CheckConstraint(
            "narrative_kind = 'markdown:v1' AND ordinal BETWEEN 0 AND 255 "
            "AND cited_payload_hash ~ '^[0-9a-f]{64}$'",
            name="chk_board_citations_identity",
        ),
        ForeignKeyConstraint(
            ["item_id", "board_id", "workspace_id", "narrative_kind"],
            [
                "board_items.id",
                "board_items.board_id",
                "board_items.workspace_id",
                "board_items.kind",
            ],
            name="board_citations_item_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["board_id", "evidence_item_key", "cited_artifact_id"],
            ["board_items.board_id", "board_items.item_key", "board_items.artifact_id"],
            name="board_citations_evidence_fkey",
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
            name="board_citations_evidence_pin_fkey",
            ondelete="RESTRICT",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    board_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    narrative_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    ordinal: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    evidence_item_key: Mapped[str] = mapped_column(String(64), nullable=False)
    cited_artifact_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    cited_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    cited_materialization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    cited_payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
