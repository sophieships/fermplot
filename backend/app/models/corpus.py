"""Ledger of canonical synthetic corpus loads and the progress of each entry."""

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import text

from app.models.base import Base


class CorpusLoad(Base):
    """Workspace-owned ledger for one canonical synthetic corpus load."""

    __tablename__ = "corpus_loads"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','running','limited','completed','failed')",
            name="chk_corpus_loads_status",
        ),
        UniqueConstraint("id", "workspace_id", name="uq_corpus_loads_id_workspace"),
        UniqueConstraint(
            "workspace_id",
            "corpus_name",
            name="uq_corpus_loads_workspace_name",
        ),
        Index("idx_corpus_loads_workspace_created", "workspace_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    corpus_name: Mapped[str] = mapped_column(String(255), nullable=False)
    corpus_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    manifest_schema_version: Mapped[int] = mapped_column(Integer, nullable=False)
    generator_revision: Mapped[str] = mapped_column(String(100), nullable=False)
    expected_run_count: Mapped[int] = mapped_column(Integer, nullable=False)
    expected_measurement_count: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    actor_label: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="pending")
    created_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    adopted_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    failed_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
        onupdate=text("CURRENT_TIMESTAMP"),
    )
    completed_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)


class CorpusLoadItem(Base):
    """Per-entry progress and adoption state for a corpus load."""

    __tablename__ = "corpus_load_items"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','running','completed','failed')",
            name="chk_corpus_load_items_status",
        ),
        CheckConstraint(
            "disposition IS NULL OR disposition IN ('created','adopted')",
            name="chk_corpus_load_items_disposition",
        ),
        UniqueConstraint(
            "corpus_load_id",
            "corpus_run_key",
            name="uq_corpus_load_items_load_key",
        ),
        UniqueConstraint("id", "workspace_id", name="uq_corpus_load_items_id_workspace"),
        ForeignKeyConstraint(
            ["corpus_load_id", "workspace_id"],
            ["corpus_loads.id", "corpus_loads.workspace_id"],
            name="corpus_load_items_load_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="corpus_load_items_run_id_fkey",
            ondelete="SET NULL (run_id)",
        ),
        Index("idx_corpus_load_items_workspace_status", "workspace_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    corpus_load_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    corpus_run_key: Mapped[str] = mapped_column(String(255), nullable=False)
    entry_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    csv_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    truth_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="pending")
    disposition: Mapped[str | None] = mapped_column(String(20), nullable=True)
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
        onupdate=text("CURRENT_TIMESTAMP"),
    )
