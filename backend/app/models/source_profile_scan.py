"""Durable progress through the staged files considered by an approval scan."""

from uuid import UUID

from sqlalchemy import ForeignKeyConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class SourceProfileScanProgress(Base):
    """The last file processed by a committed chunk of an approval scan.

    The cursor survives expiry or promotion of the file it names.

    Attributes:
        id: The job that owns this cursor.
        workspace_id: The job's workspace, enforced by its composite key.
        last_file_id: The final file ID in the most recently committed chunk.
    """

    __tablename__ = "source_profile_scan_progress"
    __table_args__ = (
        ForeignKeyConstraint(
            ["id", "workspace_id"],
            ["jobs.id", "jobs.workspace_id"],
            name="fk_source_profile_scan_progress_job",
            ondelete="CASCADE",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    last_file_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
