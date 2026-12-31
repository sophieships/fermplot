"""Workspace discussion on runs and experiments."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class Note(Base):
    """An experiment note can also name the run whose plot carries its pin.

    Attributes:
        parent_id: Thread root, kept even if the author erases its text.
        principal_id: Author identity, independent of later edits by an admin.
        actor_name: Audit display name at creation.
        time_hours: Elapsed hour at pinning, including for a source cell.
        data_source_id: Together with column_name and row_index, the original reading.
    """

    __tablename__ = "notes"
    __table_args__ = (
        CheckConstraint("run_id IS NOT NULL OR experiment_id IS NOT NULL", name="chk_notes_owner"),
        CheckConstraint("time_hours IS NULL OR run_id IS NOT NULL", name="chk_notes_time"),
        CheckConstraint(
            "num_nonnulls(data_source_id, column_name, row_index) = 0 OR "
            "(num_nonnulls(data_source_id, column_name, row_index) = 3 AND time_hours IS NOT NULL)",
            name="chk_notes_point",
        ),
        ForeignKeyConstraint(
            ["data_source_id", "run_id", "workspace_id"],
            ["data_sources.id", "data_sources.run_id", "data_sources.workspace_id"],
            name="notes_source_fkey",
        ),
        *(
            constraint
            for owner in ("run", "experiment")
            for constraint in (
                Index(f"ix_notes_{owner}", f"{owner}_id", "created_at"),
                ForeignKeyConstraint(
                    [f"{owner}_id", "workspace_id"],
                    [f"{owner}s.id", f"{owner}s.workspace_id"],
                    name=f"notes_{owner}_fkey",
                    ondelete="CASCADE",
                ),
                UniqueConstraint("id", f"{owner}_id", name=f"uq_notes_{owner}"),
                ForeignKeyConstraint(
                    ["parent_id", f"{owner}_id"],
                    ["notes.id", f"notes.{owner}_id"],
                    name=f"notes_parent_{owner}_fkey",
                    ondelete="CASCADE",
                ),
            )
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID]
    run_id: Mapped[UUID | None]
    experiment_id: Mapped[UUID | None]
    parent_id: Mapped[UUID | None]
    principal_id: Mapped[UUID]
    actor_name: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    text: Mapped[str | None] = mapped_column(String(4000))
    time_hours: Mapped[float | None]
    data_source_id: Mapped[UUID | None]
    column_name: Mapped[str | None] = mapped_column(String(255))
    row_index: Mapped[int | None]
