"""The species catalogue: what a metric counts and what a lab weighs out, with its formula."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import text

from app.models.base import Base

_FRACTION = "{0} IS NULL OR ({0} >= 0 AND {0} <= 1)"


class Species(Base):
    """One species of the platform-wide catalogue: a compound, an ion, an element or a material.

    Attributes:
        code: Primary key; the lower-case code a metric's species names.
        name: Display name, unique without case.
        formula: Chemical formula read with ``formula_kind``; absent when not known.
        formula_kind: ``molecular`` or ``empirical``, present exactly with a formula.
        charge: Net charge of the formula, zero for a row with no formula.
        ash_fraction: Grams of ash per gram of dry mass, only on an empirical formula.
        carbon_fraction: Grams of carbon per gram, only on a row with no formula.
        nitrogen_fraction: Grams of nitrogen per gram, only on a row with no formula.
        fraction_source: Where the element fractions come from, present exactly with one.
        alternative_names: Other names the row is found by, matched without case.
        inchikey: Standard InChIKey of the compound record, unique.
        pubchem_cid: PubChem compound identifier, unique.
        used_by_cells: ``yes``, ``no`` or ``not_known``: whether cells use the ingredient up.
        current_version: Version counter, advanced by each edit.
        created_at: Timestamp of creation.
        updated_at: Timestamp of last modification.
    """

    __tablename__ = "species"
    __table_args__ = (
        CheckConstraint("code ~ '^[a-z][a-z0-9_]*$'", name="chk_species_code_format"),
        CheckConstraint(
            "name = btrim(name) AND length(name) > 0", name="chk_species_name_trimmed"
        ),
        CheckConstraint(
            "formula IS NULL OR (formula = btrim(formula) AND length(formula) > 0)",
            name="chk_species_formula_trimmed",
        ),
        CheckConstraint(
            "(formula IS NULL) = (formula_kind IS NULL) "
            "AND (formula_kind IS NULL OR formula_kind IN ('molecular','empirical'))",
            name="chk_species_formula_kind",
        ),
        CheckConstraint("formula IS NOT NULL OR charge = 0", name="chk_species_charge"),
        CheckConstraint(
            "ash_fraction IS NULL OR "
            "(formula_kind = 'empirical' AND ash_fraction >= 0 AND ash_fraction < 1)",
            name="chk_species_ash_fraction",
        ),
        CheckConstraint(
            f"({_FRACTION.format('carbon_fraction')}) "
            f"AND ({_FRACTION.format('nitrogen_fraction')}) "
            "AND coalesce(carbon_fraction, 0) + coalesce(nitrogen_fraction, 0) <= 1",
            name="chk_species_element_fractions",
        ),
        CheckConstraint(
            "formula IS NULL OR (carbon_fraction IS NULL AND nitrogen_fraction IS NULL)",
            name="chk_species_formula_or_fractions",
        ),
        CheckConstraint(
            "(fraction_source IS NOT NULL) = "
            "(carbon_fraction IS NOT NULL OR nitrogen_fraction IS NOT NULL) "
            "AND (fraction_source IS NULL OR "
            "(fraction_source = btrim(fraction_source) AND length(fraction_source) > 0))",
            name="chk_species_fraction_source",
        ),
        CheckConstraint(
            "jsonb_typeof(alternative_names) = 'array'", name="chk_species_alternative_names"
        ),
        CheckConstraint(
            "inchikey ~ '^[A-Z]{14}-[A-Z]{10}-[A-Z]$'", name="chk_species_inchikey_format"
        ),
        CheckConstraint("pubchem_cid > 0", name="chk_species_pubchem_cid_positive"),
        CheckConstraint(
            "used_by_cells IN ('yes','no','not_known')", name="chk_species_used_by_cells"
        ),
        UniqueConstraint("inchikey", name="uq_species_inchikey"),
        UniqueConstraint("pubchem_cid", name="uq_species_pubchem_cid"),
        Index("uq_species_name", text("lower(name)"), unique=True),
    )

    code: Mapped[str] = mapped_column(String(50), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    formula: Mapped[str | None] = mapped_column(String(200), nullable=True)
    formula_kind: Mapped[str | None] = mapped_column(String(20), nullable=True)
    charge: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    ash_fraction: Mapped[float | None] = mapped_column(Float, nullable=True)
    carbon_fraction: Mapped[float | None] = mapped_column(Float, nullable=True)
    nitrogen_fraction: Mapped[float | None] = mapped_column(Float, nullable=True)
    fraction_source: Mapped[str | None] = mapped_column(Text, nullable=True)
    alternative_names: Mapped[Any] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    inchikey: Mapped[str | None] = mapped_column(String(27), nullable=True)
    pubchem_cid: Mapped[int | None] = mapped_column(Integer, nullable=True)
    used_by_cells: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'not_known'")
    )
    current_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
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


class SpeciesPart(Base):
    """One species a row gives, and how many moles of it one mole of the row gives.

    A row with no parts gives itself.

    Attributes:
        species_code: The row that gives the part.
        gives_species: The species given.
        gives_moles: Moles of the part per mole of the row, above zero.
    """

    __tablename__ = "species_parts"
    __table_args__ = (
        CheckConstraint(
            "gives_moles > 0 AND gives_moles < 'Infinity'::float8",
            name="chk_species_parts_moles",
        ),
        CheckConstraint("species_code <> gives_species", name="chk_species_parts_not_itself"),
        Index("idx_species_parts_gives_species", "gives_species"),
    )

    species_code: Mapped[str] = mapped_column(
        String(50), ForeignKey("species.code", ondelete="CASCADE"), primary_key=True
    )
    gives_species: Mapped[str] = mapped_column(
        String(50), ForeignKey("species.code", ondelete="RESTRICT"), primary_key=True
    )
    gives_moles: Mapped[float] = mapped_column(Float, nullable=False)


class SpeciesRevision(Base):
    """Snapshot of a species row, with its parts, before an edit.

    Attributes:
        id: Primary key UUID, auto-generated.
        species_code: The revised species.
        version: Version the snapshot holds.
        changed_by: Audit actor name of the editor.
        changed_at: When the snapshot was recorded.
        snapshot: JSONB copy of the row and its parts at that version.
    """

    __tablename__ = "species_revisions"
    __table_args__ = (
        UniqueConstraint("species_code", "version", name="uq_species_revisions_version"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    species_code: Mapped[str] = mapped_column(
        String(50), ForeignKey("species.code", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    changed_by: Mapped[str] = mapped_column(String(255), nullable=False)
    changed_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    snapshot: Mapped[Any] = mapped_column(JSONB, nullable=False)
