"""Source generation records for physical samples shared across imports."""

import uuid
from typing import Any

from sqlalchemy import ForeignKey, Index
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class SampleImport(Base):
    """Source generation association for a stable run-scoped physical sample.

    Attributes:
        sample_id: Stable physical sample identity.
        ingestion_job_id: Import generation that reported this sample.
        data_source_id: Source associated with the import generation.
    """

    __tablename__ = "sample_imports"
    endpoint_readings: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB(none_as_null=True))
    reported: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    __table_args__ = (
        Index("idx_sample_imports_ingestion_job_id", "ingestion_job_id"),
        Index("idx_sample_imports_data_source_id", "data_source_id"),
    )

    sample_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("samples.id", ondelete="CASCADE"), primary_key=True
    )
    ingestion_job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ingestion_jobs.id", ondelete="CASCADE"), primary_key=True
    )
    data_source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False
    )
