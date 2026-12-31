"""Lab files held unparsed on the retained volume until an upload reads them."""

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import text

from app.models.base import Base


class StagedSourceFile(Base):
    """A source file kept unparsed until it is promoted into an upload, deleted or expires.

    Attributes:
        id: Identity, which the uploaded file keeps when the staged file is promoted.
        workspace_id: Owning workspace.
        reservation_id: The same-workspace upload reservation that charges the staged
            bytes, absent when no retained capacity is configured.
        original_name: File name as sent.
        inbox: Watched folder and initial reading, absent for interactive uploads.
        file_path: Storage-root-relative path of the staged bytes.
        size_bytes: Byte count of the staged file.
        sha256: Hex SHA-256 of the staged bytes.
        media_type: Media type the staging admission detected.
        staged_by: Audit actor name of the principal that staged the file.
        created_at: Staging time on the database clock.
        expires_at: Database time from which the file is no longer readable and is swept.
        layout_fingerprint: The fingerprint inspection reported for the file when it was
            staged, absent when its bytes drafted no table and matched no layout.
            Matching a revision reads :class:`StagedSourceFileLayout`, never this.
    """

    __tablename__ = "staged_source_files"
    __table_args__ = (
        ForeignKeyConstraint(
            ["reservation_id", "workspace_id"],
            [
                "scientific_storage_reservations.id",
                "scientific_storage_reservations.workspace_id",
            ],
            name="fk_staged_source_files_reservation_owner",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("reservation_id", name="uq_staged_source_files_reservation"),
        UniqueConstraint("id", "workspace_id", name="uq_staged_source_files_id_workspace"),
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="chk_staged_source_files_sha256"),
        CheckConstraint("size_bytes > 0", name="chk_staged_source_files_size"),
        CheckConstraint("expires_at > created_at", name="chk_staged_source_files_expiry"),
        CheckConstraint(
            "layout_fingerprint IS NULL OR layout_fingerprint ~ '^layout-v[0-9]+:[0-9a-f]{64}$'",
            name="chk_staged_source_files_layout_fingerprint",
        ),
        Index("idx_staged_source_files_workspace_created", "workspace_id", "created_at", "id"),
        Index("idx_staged_source_files_expires", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    reservation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    original_name: Mapped[str] = mapped_column(String(255), nullable=False)
    inbox: Mapped[dict[str, object] | None] = mapped_column(JSONB(none_as_null=True))
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    media_type: Mapped[str] = mapped_column(String(255), nullable=False)
    staged_by: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    expires_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    layout_fingerprint: Mapped[str | None] = mapped_column(Text)


class StagedSourceFileLayout(Base):
    """A recorded table that admits a staged file under a revision.

    A batch or a split takes the file under a revision whose layout's sheet and fingerprint
    a row holds. Staging writes one row for the table each reviewed layout read exactly,
    each table a workbook's sheets were surveyed to hold, and a delimited file's drafted
    table. The approval job records the table the new revision reads exactly.

    Attributes:
        id: Identity.
        staged_source_file_id: The staged file, whose deletion deletes the row.
        workspace_id: The staged file's workspace.
        sheet: The worksheet the table stands on, absent for a delimited file.
        layout_fingerprint: The fingerprint of the table, as read or as drafted.
    """

    __tablename__ = "staged_source_file_layouts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["staged_source_file_id", "workspace_id"],
            ["staged_source_files.id", "staged_source_files.workspace_id"],
            name="fk_staged_source_file_layouts_file_owner",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "layout_fingerprint ~ '^layout-v[0-9]+:[0-9a-f]{64}$'",
            name="chk_staged_source_file_layouts_fingerprint",
        ),
        Index(
            "uq_staged_source_file_layouts_table",
            "staged_source_file_id",
            "sheet",
            "layout_fingerprint",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "idx_staged_source_file_layouts_workspace_fingerprint",
            "workspace_id",
            "layout_fingerprint",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    staged_source_file_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    sheet: Mapped[str | None] = mapped_column(Text)
    layout_fingerprint: Mapped[str] = mapped_column(Text, nullable=False)


class SourcePreviewJob(Base):
    """Private request and result, deleted on promotion, deletion or expiry sweep."""

    __tablename__ = "source_preview_jobs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["id", "workspace_id"],
            ["jobs.id", "jobs.workspace_id"],
            name="fk_source_preview_job",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["source_file_id", "workspace_id"],
            ["staged_source_files.id", "staged_source_files.workspace_id"],
            name="fk_source_preview_file",
            ondelete="CASCADE",
        ),
        Index("idx_source_preview_file", "source_file_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    source_file_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    request: Mapped[str] = mapped_column(Text)
    catalog_epoch: Mapped[int] = mapped_column(BigInteger)
    result: Mapped[str | None] = mapped_column(Text)
    layout_signature: Mapped[str | None] = mapped_column(Text)
