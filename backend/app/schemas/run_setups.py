"""Plans are declarations of intent only. No observed value is an input."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from app.schemas.common import Closed, CommandReceiptRead, Digest, FiniteNumber, Revision
from app.schemas.experiment_design import ConditionValue
from app.schemas.run_solutions import RunSolutionDeclare
from app.schemas.runs import RunCommandReceiptRead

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
    planned_sampling_times: str | None = Field(
        default=None, max_length=2000, exclude_if=lambda value: value is None
    )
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
    vessel_id: UUID | None = None
    medium_recipes: list[str] = Field(default_factory=list)


class TemplateSave(Closed):
    source: SetupSource
    name: Name
    fields: SetupFields


class FollowUp(Closed):
    unit_id: UUID
    vessel_id: UUID | None
    source: SetupSource | None = None
    copy_label: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
        | None
    ) = None
    values: list[ConditionValue] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def planned_copy(self) -> "FollowUp":
        if self.values and self.copy_label is None:
            raise ValueError("Only a new unit can have new planned values.")
        if any(item.kind != "planned" or item.unit_id != self.unit_id for item in self.values):
            raise ValueError("Use planned values from the chosen unit.")
        return self


class DraftFields(SetupFields):
    name: Name
    assignment: FollowUp | None = None


class FollowUpDesign(Closed):
    id: UUID
    record_revision: Revision


class StartRunsReceipt(RunCommandReceiptRead):
    run_ids: list[UUID]


class StartRuns(Closed):
    source: SetupSource | None
    experiment: FollowUpDesign | None = None
    runs: Annotated[list[DraftFields], Field(min_length=1, max_length=24)]

    def sources(self) -> list[SetupSource]:
        refs = {self.source, *(row.assignment.source for row in self.runs if row.assignment)}
        return sorted((ref for ref in refs if ref), key=lambda item: item.id)

    @model_validator(mode="after")
    def unique_names(self) -> "StartRuns":
        if not self.experiment and not self.source:
            raise ValueError("Choose a setup or an experiment.")
        if any(bool(row.assignment) != bool(self.experiment) for row in self.runs):
            raise ValueError("Choose a planned unit for every run in the experiment.")
        if len({row.name.casefold() for row in self.runs}) != len(self.runs):
            raise ValueError("Give each run a different name.")
        return self


class TemplateResult(Closed):
    kind: Literal["run_template"]
    id: UUID
    record_revision: Revision


class TemplateReceipt(CommandReceiptRead[TemplateResult]):
    pass
