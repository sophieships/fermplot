"""The series of one staged file that a split command read into runs of their own."""

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import text

from app.models.base import Base


class SourceFileSplitSeries(Base):
    """One series of a split file, with the run, source and job the split made for it.

    Attributes:
        id: Identity.
        workspace_id: Owning workspace.
        receipt_id: The split command's receipt, whose id is the split's.
        position: The series' place in the command's rows.
        series: The label the source's layout profile selects.
        run_id: The run the series is read into.
        data_source_id: The series' own source of the split file.
        job_id: The ingestion job the command queued for that source.
        created_at: When the command committed.
    """

    __tablename__ = "source_file_split_series"
    __table_args__ = (
        UniqueConstraint("receipt_id", "position", name="uq_source_file_split_series_position"),
        UniqueConstraint("receipt_id", "series", name="uq_source_file_split_series_label"),
        UniqueConstraint("receipt_id", "run_id", name="uq_source_file_split_series_run"),
        UniqueConstraint("job_id", name="uq_source_file_split_series_job"),
        CheckConstraint("position >= 0", name="chk_source_file_split_series_position"),
        CheckConstraint(
            "char_length(series) > 0 AND series = btrim(series)",
            name="chk_source_file_split_series_label",
        ),
        ForeignKeyConstraint(
            ["receipt_id", "workspace_id"],
            ["command_receipts.id", "command_receipts.workspace_id"],
            name="source_file_split_series_receipt_id_fkey",
            ondelete="CASCADE",
            deferrable=True,
            initially="DEFERRED",
        ),
        ForeignKeyConstraint(
            ["data_source_id", "run_id", "workspace_id"],
            ["data_sources.id", "data_sources.run_id", "data_sources.workspace_id"],
            name="source_file_split_series_source_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["job_id", "data_source_id"],
            ["ingestion_jobs.id", "ingestion_jobs.data_source_id"],
            name="source_file_split_series_job_id_fkey",
            ondelete="CASCADE",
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
    receipt_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    series: Mapped[str] = mapped_column(String(255), nullable=False)
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    data_source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
