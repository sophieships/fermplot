"""Declarations and read models for a run's solutions and their composition."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints

from app.schemas.common import Closed, FiniteNumber
from app.schemas.run_volumes import DensityFromConstant, MetricReference
from app.schemas.species import SpeciesCode

SolutionName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]
UnitSymbol = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
LotText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class SpeciesLineDeclaration(Closed):
    """The strength of a species or ingredient, with its density for a volume fraction."""

    kind: Literal["species"]
    species: SpeciesCode
    value: FiniteNumber
    unit: UnitSymbol
    used_by_cells: Literal["yes", "no"] | None = None
    density: DensityFromConstant | None = None


class StockLineDeclaration(Closed):
    """A dose of another solution on the same run, stated per volume of the containing solution."""

    kind: Literal["solution"]
    solution_id: UUID
    value: FiniteNumber
    unit: UnitSymbol


SolutionLineDeclaration = Annotated[
    SpeciesLineDeclaration | StockLineDeclaration, Field(discriminator="kind")
]


class BottleScale(Closed):
    """A bottle scale's resolution in grams and the elapsed hours of declared bottle changes."""

    resolution_g: FiniteNumber
    change_hours: Annotated[list[FiniteNumber], Field(max_length=500)] = Field(default_factory=list)


class RunSolutionDeclare(Closed):
    """A named recipe with optional delivery channel, density, lot and bottle scale."""

    name: SolutionName
    channel_metric_id: UUID | None = None
    lines: Annotated[list[SolutionLineDeclaration], Field(max_length=100)]
    density: DensityFromConstant | None = None
    lot: LotText | None = None
    bottle: BottleScale | None = None


class AdditionDeclare(Closed):
    """An amount of the solution put into the vessel at an elapsed hour."""

    time_hours: FiniteNumber
    amount: FiniteNumber
    unit: UnitSymbol


class RunSolutionAdditionRead(BaseModel):
    """A stored addition with who added it and when."""

    id: UUID
    time_hours: float
    amount: float
    unit: str
    actor_name: str
    declared_at: datetime


class SolutionHolds(BaseModel):
    """Species strengths on their stated bases and names of stocks without recipes."""

    per_gram: dict[str, float]
    per_liter: dict[str, float]
    without_recipe: list[str]


class SolutionNotBuilt(BaseModel):
    """The code and message for a recipe that cannot build against the current catalog."""

    code: str
    message: str


class RunSolutionRead(BaseModel):
    """A stored recipe with delivery details and either flattened strengths or a refusal."""

    id: UUID
    declaration: RunSolutionDeclare
    channel: MetricReference | None
    holds: SolutionHolds | None
    not_built: SolutionNotBuilt | None
    additions: list[RunSolutionAdditionRead]
    actor_name: str
    declared_at: datetime


class RunSolutionsResponse(BaseModel):
    """The visible run's solutions, ordered by name."""

    run_id: UUID
    solutions: list[RunSolutionRead]
