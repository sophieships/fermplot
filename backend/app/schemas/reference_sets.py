from typing import Literal
from uuid import UUID

from pydantic import Field, field_validator

from app.schemas.common import Closed, CommandReceiptRead, FiniteFloat, ResponseModel, Revision
from app.schemas.data_revision import RunDataRevision
from app.schemas.run_comparison_treatments import TreatmentPanel


class ReferenceCreate(Closed):
    name: str = Field(min_length=1, max_length=120)
    run_ids: list[UUID] = Field(min_length=1, max_length=48)

    @field_validator("name", mode="before")
    @classmethod
    def strip_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("run_ids")
    @classmethod
    def distinct_runs(cls, value: list[UUID]) -> list[UUID]:
        if len(set(value)) != len(value):
            raise ValueError("Choose each run once.")
        return sorted(value)


class ReferenceResult(Closed):
    kind: Literal["reference_set"]
    id: UUID
    record_revision: Revision


class ReferenceReceipt(CommandReceiptRead[ReferenceResult], Closed):
    pass


class ReferenceSetRead(ResponseModel):
    id: UUID
    name: str
    run_ids: list[UUID]
    names: dict[str, str]
    archived: bool
    archived_run_ids: list[UUID]
    record_revision: Revision


class ReferenceDifference(ResponseModel):
    hours: FiniteFloat
    value: FiniteFloat
    n: int
    difference: FiniteFloat
    brackets: dict[str, tuple[FiniteFloat, FiniteFloat]]


class ReferenceBand(ResponseModel):
    panel: TreatmentPanel
    hours: list[FiniteFloat]
    target: list[FiniteFloat | None]
    n: list[int]
    low: list[FiniteFloat | None]
    median: list[FiniteFloat | None]
    high: list[FiniteFloat | None]
    individual: dict[str, list[FiniteFloat | None]]
    observed: dict[str, list[tuple[FiniteFloat, FiniteFloat]]]
    gaps: dict[str, list[int]]
    stepped: bool
    excluded: dict[str, str]
    outside_count: int
    differences: list[ReferenceDifference]
    between_count: int
    between: list[ReferenceDifference]


class WithheldMetric(ResponseModel):
    panel: TreatmentPanel
    reason: str
    excluded: dict[str, str]


class ReferenceComparison(ResponseModel):
    input_revisions: list[RunDataRevision]
    record_revision: Revision
    names: dict[str, str]
    anchor: str | None
    bands: list[ReferenceBand]
    withheld: list[WithheldMetric]
