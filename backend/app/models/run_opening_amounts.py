"""Zero opening amounts declared for a species in a run."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class RunOpeningAmount(Base):
    """The current declaration that a run held zero of a species at inoculation.

    Attributes:
        id: Declaration identity.
        run_id: Run the declaration applies to.
        workspace_id: Workspace that owns the run.
        species: Catalogue species code.
        reason: The declarer's explanation for zero.
        principal_id: Principal who made the declaration.
        actor_name: The principal's audit name at that time.
        declared_at: Time of declaration.
    """

    __tablename__ = "run_opening_amounts"
    __table_args__ = (
        UniqueConstraint("run_id", "species", name="uq_run_opening_amounts_run_species"),
        ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            ondelete="CASCADE",
            name="run_opening_amounts_run_id_fkey",
        ),
        CheckConstraint(
            "length(reason) <= 500 AND reason ~ '[^[:space:]]'",
            name="chk_run_opening_amounts_reason",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    run_id: Mapped[UUID] = mapped_column(nullable=False)
    workspace_id: Mapped[UUID] = mapped_column(nullable=False)
    species: Mapped[str] = mapped_column(String(50), ForeignKey("species.code"), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    principal_id: Mapped[UUID] = mapped_column(nullable=False)
    actor_name: Mapped[str] = mapped_column(String(255), nullable=False)
    declared_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
