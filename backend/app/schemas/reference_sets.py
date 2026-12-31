from typing import Literal
from uuid import UUID

from pydantic import Field, field_validator

from app.schemas.common import Closed, CommandReceiptRead, FiniteFloat, ResponseModel, Revision
from app.schemas.data_revision import RunDataRevision
from app.schemas.run_comparison_treatments import TreatmentPanel


class ReferenceCreate(Closed):
    name: str = Field(min_length=1, max_length=120)
    run_ids: list[UUID] = Field(min_length=1, max_length=11)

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
    archived: bool


class ReferenceBand(ResponseModel):
    panel: TreatmentPanel
    hours: list[FiniteFloat]
    target: list[FiniteFloat | None]
    n: list[int]
    low: list[FiniteFloat | None]
    median: list[FiniteFloat | None]
    high: list[FiniteFloat | None]
    individual: dict[str, list[FiniteFloat | None]]
    differences: dict[int, FiniteFloat]


class ReferenceComparison(ResponseModel):
    input_revisions: list[RunDataRevision]
    names: dict[str, str]
    anchor: str | None
    bands: list[ReferenceBand]
