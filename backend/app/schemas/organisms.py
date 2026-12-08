"""Request and response bodies of the organism catalogue routes."""

from datetime import datetime
from typing import Annotated, Any

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    Strict,
    StrictBool,
    StringConstraints,
    model_validator,
)
from pydantic.experimental.missing_sentinel import MISSING

from app.core.listing import OffsetPage
from app.schemas.common import JsonInteger

ORGANISM_CODE_PATTERN = r"^[a-z][a-z0-9_]*$"
OrganismCode = Annotated[str, StringConstraints(pattern=ORGANISM_CODE_PATTERN, max_length=50)]


def _strip(value: Any) -> Any:
    return value.strip() if isinstance(value, str) else value


ScientificName = Annotated[str, Field(min_length=1, max_length=200), BeforeValidator(_strip)]
TaxonomyId = JsonInteger[Annotated[int, Strict(), Field(ge=1, le=2147483647)]]


class OrganismRead(BaseModel):
    """One catalogue organism, active or not."""

    model_config = ConfigDict(from_attributes=True)

    code: str
    scientific_name: str
    ncbi_taxonomy_id: int
    is_active: bool
    created_at: datetime
    updated_at: datetime


class OrganismListResponse(OffsetPage):
    """One offset page of the catalogue, ordered by scientific name."""

    paging_after = "organisms"
    organisms: list[OrganismRead]


class OrganismCreate(BaseModel):
    """A new species for the catalogue; its code never changes afterwards."""

    model_config = ConfigDict(extra="forbid")

    code: OrganismCode
    scientific_name: ScientificName
    ncbi_taxonomy_id: TaxonomyId


class OrganismUpdate(BaseModel):
    """A rename, re-identification, deactivation or reactivation of one organism."""

    model_config = ConfigDict(extra="forbid")

    scientific_name: ScientificName | MISSING = MISSING
    ncbi_taxonomy_id: TaxonomyId | MISSING = MISSING
    is_active: StrictBool | MISSING = MISSING

    @model_validator(mode="after")
    def _require_one_field(self) -> "OrganismUpdate":
        if not self.model_fields_set:
            raise ValueError("at least one organism field must be provided")
        return self
