"""The staged files one batch command planned to ingest, and what became of each."""

import uuid
from datetime import datetime
from enum import StrEnum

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


class BatchFilePlace(StrEnum):
    """Where a batch file is read: an existing run, a planned unit, or a new run."""

    RUN = "run"
    UNIT = "unit"
    NEW_RUN = "new_run"


class BatchFileOutcome(StrEnum):
    """What became of a batch file once its own upload command ran, or the batch skipped it."""

    QUEUED = "queued"
    SKIPPED = "skipped"
    REFUSED = "refused"


def _same_workspace(
    columns: list[str], table: str, keys: list[str], ondelete: str = "CASCADE"
) -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        [*columns, "workspace_id"],
        [f"{table}.{key}" for key in (*keys, "workspace_id")],
        name=f"source_file_batch_files_{columns[0]}_fkey",
        ondelete=ondelete,
    )


class SourceFileBatchFile(Base):
    """One staged file of a batch: where it goes, and the job, skip or refusal it came to.

    Attributes:
        id: Identity.
        workspace_id: Owning workspace.
        receipt_id: The batch command's receipt, whose id is the batch's.
        position: The file's place in the command's rows.
        source_file_id: The staged file, whose id its upload and data source keep.
        filename: The staged file's name.
        source_profile_revision_id: The approved revision the file is read under.
        timezone: The zone its naive times are read in, if any.
        place: ``run``, ``unit`` or ``new_run``; null for a file skipped as a duplicate.
        run_id: The existing run it is read into, null once that run is deleted.
        experiment_id: The planned unit's study, null once that unit is deleted.
        unit_id: The planned unit it is read into, null once that unit is deleted.
        expected_record_revision: The study's revision when the batch was planned.
        new_run_name: The name of the new run it is read into.
        outcome: Null while pending, then ``queued``, ``skipped`` or ``refused``.
        code: Why it was skipped or refused.
        data_source_id: The source its upload command created.
        job_id: The ingestion job its upload command queued.
        created_at: When the batch command committed.
    """

    __tablename__ = "source_file_batch_files"
    __table_args__ = (
        UniqueConstraint("receipt_id", "position", name="uq_source_file_batch_files_position"),
        UniqueConstraint(
            "receipt_id", "source_file_id", name="uq_source_file_batch_files_source_file"
        ),
        UniqueConstraint("job_id", name="uq_source_file_batch_files_job"),
        CheckConstraint("position >= 0", name="chk_source_file_batch_files_position"),
        CheckConstraint(
            "CASE place "
            "WHEN 'run' THEN "
            "num_nonnulls(unit_id, experiment_id, expected_record_revision, new_run_name) = 0 "
            "WHEN 'unit' THEN num_nonnulls(run_id, new_run_name) = 0 "
            "AND expected_record_revision IS NOT NULL "
            "AND (unit_id IS NULL) = (experiment_id IS NULL) "
            "WHEN 'new_run' THEN "
            "num_nonnulls(run_id, unit_id, experiment_id, expected_record_revision) = 0 "
            "AND new_run_name IS NOT NULL AND char_length(new_run_name) > 0 "
            "AND new_run_name = btrim(new_run_name) "
            "ELSE place IS NULL AND num_nonnulls("
            "run_id, unit_id, experiment_id, expected_record_revision, new_run_name) = 0 "
            "END",
            name="chk_source_file_batch_files_place",
        ),
        CheckConstraint(
            "CASE "
            "WHEN outcome = 'queued' THEN "
            "code IS NULL AND data_source_id IS NOT NULL AND job_id IS NOT NULL "
            "WHEN outcome IN ('skipped', 'refused') THEN "
            "code IS NOT NULL AND data_source_id IS NULL AND job_id IS NULL "
            "ELSE outcome IS NULL AND num_nonnulls(code, data_source_id, job_id) = 0 "
            "AND place IS NOT NULL "
            "END",
            name="chk_source_file_batch_files_outcome",
        ),
        ForeignKeyConstraint(
            ["receipt_id", "workspace_id"],
            ["command_receipts.id", "command_receipts.workspace_id"],
            name="source_file_batch_files_receipt_id_fkey",
            ondelete="CASCADE",
            deferrable=True,
            initially="DEFERRED",
        ),
        _same_workspace(["source_profile_revision_id"], "source_profile_revisions", ["id"]),
        _same_workspace(["run_id"], "runs", ["id"], "SET NULL (run_id)"),
        _same_workspace(
            ["unit_id", "experiment_id"],
            "experiment_design_units",
            ["id", "experiment_id"],
            "SET NULL (unit_id, experiment_id)",
        ),
        _same_workspace(["data_source_id"], "data_sources", ["id"]),
        ForeignKeyConstraint(
            ["job_id", "data_source_id"],
            ["ingestion_jobs.id", "ingestion_jobs.data_source_id"],
            name="source_file_batch_files_job_id_fkey",
            ondelete="CASCADE",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    receipt_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    source_file_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    source_profile_revision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    timezone: Mapped[str | None] = mapped_column(String(64))
    place: Mapped[str | None] = mapped_column(String(16))
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    experiment_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    unit_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    expected_record_revision: Mapped[int | None] = mapped_column(Integer)
    new_run_name: Mapped[str | None] = mapped_column(String(255))
    outcome: Mapped[str | None] = mapped_column(String(16))
    code: Mapped[str | None] = mapped_column(String(64))
    data_source_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    job_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
