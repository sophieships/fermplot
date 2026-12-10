"""A person's declaration of how a source's elapsed time relates to its run's time."""

import uuid
from datetime import datetime
from typing import Literal

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import text

from app.models.base import Base


class SourceClockAlignment(Base):
    """The declared alignment of one elapsed-time data source; withdrawing it deletes the row.

    A trigger refuses a row whose source's ``origin_provenance`` is not ``relative_frame``,
    and a second refuses moving an aligned source out of that frame.

    Attributes:
        id: Primary key UUID, named by the window evidence that consumed the alignment.
        workspace_id: Required direct workspace owner, the source's.
        run_id: Run that owns the source.
        data_source_id: Source whose elapsed time is aligned; one alignment per source.
        kind: The statement declared (``run_zero``: the source's zero is the run's zero).
        principal_id: Principal who declared it.
        actor_name: That principal's audit name at the declaration.
        declared_at: Instant of the declaration.
    """

    __tablename__ = "source_clock_alignments"
    __table_args__ = (
        UniqueConstraint("data_source_id", name="uq_source_clock_alignments_data_source"),
        ForeignKeyConstraint(
            ["data_source_id", "run_id", "workspace_id"],
            ["data_sources.id", "data_sources.run_id", "data_sources.workspace_id"],
            name="source_clock_alignments_data_source_id_fkey",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "kind IN ('run_zero')",
            name="chk_source_clock_alignments_kind",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    data_source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    kind: Mapped[Literal["run_zero"]] = mapped_column(String(32), nullable=False)
    principal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    actor_name: Mapped[str] = mapped_column(String(255), nullable=False)
    declared_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
