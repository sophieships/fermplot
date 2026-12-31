from typing import Annotated, Self
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from app.schemas.audit import ChangeReasonPayload
from app.schemas.common import Closed, FiniteNumber, InstantText, JsonInteger
from app.schemas.runs import RunCommandReceiptRead


class SeedLinkReceipt(RunCommandReceiptRead):
    added: int


Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class SeedTransfer(Closed):
    run_id: UUID
    source_run_id: UUID | None = None
    bank: Label | None = None
    lot: Label | None = None
    passage: JsonInteger | None = Field(default=None, ge=0, le=2147483647)
    transferred_at: InstantText | None = None
    volume_ml: FiniteNumber | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def one_source(self) -> Self:
        if self.source_run_id is None:
            if self.bank is None:
                raise ValueError("Choose a source run or name a vial or bank.")
        elif any(value is not None for value in (self.bank, self.lot, self.passage)):
            raise ValueError("Only a vial or bank can have a lot or passage.")
        return self


class SeedLinkRead(SeedTransfer):
    id: UUID


class SeedLinkChange(ChangeReasonPayload, Closed):
    add: list[SeedTransfer] = Field(default_factory=list, max_length=200)
    remove: UUID | None = None
    skip_existing: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def one_action(self) -> Self:
        if bool(self.add) == (self.remove is not None):
            raise ValueError("Add links or remove one link.")
        return self


class SeedRun(Closed):
    id: UUID
    name: str
    strain: str | None
    status: str


class SeedTrain(Closed):
    runs: list[SeedRun]
    links: list[SeedLinkRead]
