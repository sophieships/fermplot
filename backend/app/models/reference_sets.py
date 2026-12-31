from uuid import UUID

from sqlalchemy import ForeignKey, ForeignKeyConstraint, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class ReferenceSet(Base):
    """A named selection, without cached readings or statistics."""

    __tablename__ = "reference_sets"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id"),
        UniqueConstraint("workspace_id", "name"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    record_revision: Mapped[int] = mapped_column(default=1)
    name: Mapped[str] = mapped_column(String(120))


class ReferenceMember(Base):
    __tablename__ = "reference_members"
    __table_args__ = (
        ForeignKeyConstraint(
            ["set_id", "workspace_id"],
            ["reference_sets.id", "reference_sets.workspace_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["run_id", "workspace_id"], ["runs.id", "runs.workspace_id"], ondelete="CASCADE"
        ),
    )
    set_id: Mapped[UUID] = mapped_column(primary_key=True)
    run_id: Mapped[UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID]
