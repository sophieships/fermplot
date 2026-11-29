"""The organism catalogue: the species a run grew, joined to NCBI Taxonomy by its identifier."""

from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, Index, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import TIMESTAMP
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import text

from app.models.base import Base


class Organism(Base):
    """One species of the platform-wide organism catalogue, named as NCBI Taxonomy names it.

    Attributes:
        code: Primary key; the scientific name in lower case with ``_`` for each space.
        scientific_name: The species name NCBI gives for the identifier, unique without case.
        ncbi_taxonomy_id: NCBI Taxonomy identifier; the identity published data joins on.
        is_active: Whether the organism can be newly chosen for a run.
        created_at: Timestamp of creation.
        updated_at: Timestamp of last modification.
    """

    __tablename__ = "organisms"
    __table_args__ = (
        CheckConstraint("code ~ '^[a-z][a-z0-9_]*$'", name="chk_organisms_code_format"),
        CheckConstraint(
            "scientific_name = btrim(scientific_name) AND length(scientific_name) > 0",
            name="chk_organisms_scientific_name_trimmed",
        ),
        CheckConstraint(
            "ncbi_taxonomy_id > 0", name="chk_organisms_ncbi_taxonomy_id_positive"
        ),
        UniqueConstraint("ncbi_taxonomy_id", name="uq_organisms_ncbi_taxonomy_id"),
        Index("uq_organisms_scientific_name", text("lower(scientific_name)"), unique=True),
    )

    code: Mapped[str] = mapped_column(String(50), primary_key=True)
    scientific_name: Mapped[str] = mapped_column(String(200), nullable=False)
    ncbi_taxonomy_id: Mapped[int] = mapped_column(Integer, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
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
