"""Plans are declarations of intent only. No observed value is an input."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from app.schemas.common import Closed, CommandReceiptRead, Digest, FiniteNumber, Revision
from app.schemas.run_solutions import RunSolutionDeclare

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]


class SetupFields(Closed):
    strain: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
        | None
    )
    medium: Name | None
    temperature_c: Annotated[FiniteNumber, Field(gt=-273.15)] | None
    ph: Annotated[FiniteNumber, Field(ge=0, le=14)] | None
    agitation_rpm: Annotated[FiniteNumber, Field(ge=0)] | None
    planned_feeds: Annotated[str, Field(max_length=2000)] | None
    tags: list[Name]


class SetupSnapshot(Closed):
    fields: SetupFields
    organism_code: str | None
    operation_mode: str | None
    timezone: str | None
    metrics: list[str]
    design_conditions: list[str]
    recipes: dict[UUID, RunSolutionDeclare]


class SetupSource(Closed):
    kind: Literal["run", "run_template"]
    id: UUID
    digest: Digest


class SetupPreview(Closed):
    source: SetupSource
    name: str
    revision: Revision
    next_number: str
    vessel: str | None
    setup: SetupSnapshot


class TemplateSave(Closed):
    source: SetupSource
    name: Name
    fields: SetupFields


class DraftFields(SetupFields):
    name: Name


class StartRuns(Closed):
    source: SetupSource
    runs: Annotated[list[DraftFields], Field(min_length=1, max_length=24)]

    @model_validator(mode="after")
    def unique_names(self) -> "StartRuns":
        if len({row.name.casefold() for row in self.runs}) != len(self.runs):
            raise ValueError("Give each run a different name.")
        return self


class TemplateResult(Closed):
    kind: Literal["run_template"]
    id: UUID
    record_revision: Revision


class TemplateReceipt(CommandReceiptRead[TemplateResult]):
    pass
