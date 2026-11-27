"""Response bodies of the species catalogue's read route."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.core.listing import OffsetPage

FormulaKind = Literal["molecular", "empirical"]
UsedByCells = Literal["yes", "no", "not_known"]


class SpeciesPartRead(BaseModel):
    """One part a row gives, with the grams of it in one gram of the row, computed on read."""

    species: str
    moles: float
    grams_per_gram: float


class SpeciesRead(BaseModel):
    """One catalogue row with the numbers its formula gives, computed on read."""

    code: str
    name: str
    formula: str | None
    formula_kind: FormulaKind | None
    charge: int
    ash_fraction: float | None
    carbon_fraction: float | None
    nitrogen_fraction: float | None
    fraction_source: str | None
    alternative_names: list[str]
    inchikey: str | None
    pubchem_cid: int | None
    used_by_cells: UsedByCells
    gives: list[SpeciesPartRead]
    molar_mass: float | None = Field(
        description="Grams per mole, per carbon mole for an empirical formula"
    )
    degree_of_reduction: float | None
    version: int
    created_at: datetime
    updated_at: datetime


class SpeciesListResponse(OffsetPage):
    """One offset page of the catalogue, ordered by name."""

    paging_after = "species"
    species: list[SpeciesRead]
