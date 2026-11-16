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
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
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
        file_path: Storage-root-relative path of the staged bytes.
        size_bytes: Byte count of the staged file.
        sha256: Hex SHA-256 of the staged bytes.
        media_type: Media type the staging admission detected.
        staged_by: Audit actor name of the principal that staged the file.
        created_at: Staging time on the database clock.
        expires_at: Database time from which the file is no longer readable and is swept.
        layout_fingerprint: The fingerprint inspection reported for the file when it was
            staged, absent when its bytes drafted no table and matched no layout.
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
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="chk_staged_source_files_sha256"),
        CheckConstraint("size_bytes > 0", name="chk_staged_source_files_size"),
        CheckConstraint("expires_at > created_at", name="chk_staged_source_files_expiry"),
        CheckConstraint(
            "layout_fingerprint IS NULL OR layout_fingerprint ~ '^layout-v[0-9]+:[0-9a-f]{64}$'",
            name="chk_staged_source_files_layout_fingerprint",
        ),
        Index("idx_staged_source_files_workspace_created", "workspace_id", "created_at", "id"),
        Index("idx_staged_source_files_expires", "expires_at"),
        Index(
            "idx_staged_source_files_workspace_fingerprint", "workspace_id", "layout_fingerprint"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    reservation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    original_name: Mapped[str] = mapped_column(String(255), nullable=False)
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
