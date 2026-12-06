"""Immutable versions of the organization's analysis conventions."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class AnalysisConventionVersion(Base):
    """One global version of the organization's analysis conventions.

    Attributes:
        id: Identity available for references to this version.
        version: Positive version number. The highest number is current.
        document: Settings for analysis in a versioned JSON document.
        document_digest: SHA-256 digest of the canonical JSON document.
        reason: Why this version was created.
        actor_name: Name of the actor who created the version.
        audit_log_id: Optional reference by ID to the partitioned audit table.
        created_at: Database creation time.
    """

    __tablename__ = "analysis_convention_versions"
    __table_args__ = (
        UniqueConstraint("version", name="uq_analysis_convention_versions_version"),
        CheckConstraint("version >= 1", name="chk_analysis_convention_versions_positive"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=text("uuid_generate_v4()"))
    version: Mapped[int] = mapped_column()
    document: Mapped[dict[str, object]] = mapped_column(JSONB)
    document_digest: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(Text)
    actor_name: Mapped[str] = mapped_column(String(255))
    audit_log_id: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=text("CURRENT_TIMESTAMP")
    )
