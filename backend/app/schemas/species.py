"""Request and response bodies of the species catalogue routes."""

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    Strict,
    StringConstraints,
    field_validator,
    model_validator,
)
from pydantic.experimental.missing_sentinel import MISSING

from app.core.listing import OffsetPage
from app.schemas.common import FiniteNumber, JsonInteger

SpeciesCode = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$", max_length=50)]


def _strip(value: Any) -> Any:
    return value.strip() if isinstance(value, str) else value


def _strip_each(value: Any) -> Any:
    return [_strip(item) for item in value] if isinstance(value, list) else value


Text = Annotated[str, Strict(), Field(min_length=1, max_length=200), BeforeValidator(_strip)]
FormulaKind = Literal["molecular", "empirical"]
Charge = JsonInteger[Annotated[int, Strict(), Field(ge=-2147483648, le=2147483647)]]
AshFraction = Annotated[FiniteNumber, Field(ge=0, lt=1)]
ElementFraction = Annotated[FiniteNumber, Field(ge=0, le=1)]
Source = Annotated[str, Strict(), Field(min_length=1, max_length=2000), BeforeValidator(_strip)]
AlternativeNames = Annotated[list[Text], Field(max_length=100), BeforeValidator(_strip_each)]
InChIKey = Annotated[str, Strict(), StringConstraints(pattern=r"^[A-Z]{14}-[A-Z]{10}-[A-Z]$")]
PubChemCid = JsonInteger[Annotated[int, Strict(), Field(ge=1, le=2147483647)]]
UsedByCells = Literal["yes", "no", "not_known"]


class SpeciesPartInput(BaseModel):
    """One species a row gives, and the moles of it in one mole of the row."""

    model_config = ConfigDict(extra="forbid")

    species: SpeciesCode
    moles: Annotated[FiniteNumber, Field(gt=0)]


Parts = Annotated[list[SpeciesPartInput], Field(max_length=20)]


def _unique_parts(parts: list[SpeciesPartInput]) -> list[SpeciesPartInput]:
    codes = [part.species for part in parts]
    if len(set(codes)) != len(codes):
        raise ValueError("each part species appears once")
    return parts


class SpeciesCreate(BaseModel):
    """A new catalogue row; its code never changes afterwards."""

    model_config = ConfigDict(extra="forbid")

    code: SpeciesCode
    name: Text
    formula: Text | None = None
    formula_kind: FormulaKind | None = None
    charge: Charge = 0
    ash_fraction: AshFraction | None = None
    carbon_fraction: ElementFraction | None = None
    nitrogen_fraction: ElementFraction | None = None
    fraction_source: Source | None = None
    alternative_names: AlternativeNames = Field(default_factory=list)
    inchikey: InChIKey | None = None
    pubchem_cid: PubChemCid | None = None
    used_by_cells: UsedByCells = "not_known"
    gives: Parts = Field(default_factory=list)

    @field_validator("gives")
    @classmethod
    def _parts_once(cls, parts: list[SpeciesPartInput]) -> list[SpeciesPartInput]:
        return _unique_parts(parts)

    @model_validator(mode="after")
    def _kind_with_formula(self) -> "SpeciesCreate":
        if (self.formula is None) != (self.formula_kind is None):
            raise ValueError("formula and formula_kind are given together")
        return self


class SpeciesUpdate(BaseModel):
    """A change to one catalogue row; ``gives`` replaces every part it gives."""

    model_config = ConfigDict(extra="forbid")

    name: Text | MISSING = MISSING
    formula: Text | None | MISSING = MISSING
    formula_kind: FormulaKind | None | MISSING = MISSING
    charge: Charge | MISSING = MISSING
    ash_fraction: AshFraction | None | MISSING = MISSING
    carbon_fraction: ElementFraction | None | MISSING = MISSING
    nitrogen_fraction: ElementFraction | None | MISSING = MISSING
    fraction_source: Source | None | MISSING = MISSING
    alternative_names: AlternativeNames | MISSING = MISSING
    inchikey: InChIKey | None | MISSING = MISSING
    pubchem_cid: PubChemCid | None | MISSING = MISSING
    used_by_cells: UsedByCells | MISSING = MISSING
    gives: Parts | MISSING = MISSING

    @field_validator("gives")
    @classmethod
    def _parts_once(cls, parts: list[SpeciesPartInput]) -> list[SpeciesPartInput]:
        return _unique_parts(parts)

    @model_validator(mode="after")
    def _require_one_field(self) -> "SpeciesUpdate":
        if not self.model_fields_set:
            raise ValueError("at least one species field must be provided")
        if ("formula" in self.model_fields_set) != ("formula_kind" in self.model_fields_set):
            raise ValueError("formula and formula_kind are changed together")
        if (self.formula is None) != (self.formula_kind is None):
            raise ValueError("formula and formula_kind are given together")
        return self


class SpeciesPartRead(BaseModel):
    """One part a row gives, with the grams of it in one gram of the row, computed on read."""

    species: str
    moles: float
    grams_per_gram: float


class SpeciesCitationRead(BaseModel):
    """The source and experimental basis of a published biomass composition."""

    organism_code: str
    strain: str | None
    conditions: str
    elements_supported: list[Literal["carbon", "nitrogen", "electrons"]]
    oxygen_basis: Literal["measured", "reconciled", "not assayed"]
    ash_basis: Literal["measured", "residual", "not given"]
    basis_note: str | None
    authors: str
    year: str
    title: str
    journal: str | None
    doi: str | None
    url: str | None
    locator: str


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
    citation: SpeciesCitationRead | None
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
