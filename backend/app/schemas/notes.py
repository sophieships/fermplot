from datetime import datetime
from typing import Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from app.schemas.common import Closed, FiniteNumber, ResponseModel
from app.schemas.curation import PointAddress

Subject = Literal["run", "experiment"]


class NoteText(Closed):
    text: str = Field(min_length=1, max_length=4000, pattern=r"\S")


class NoteEdit(NoteText):
    edited_at: datetime | None


class NoteCreate(NoteText):
    parent_id: UUID | None = None
    run_id: UUID | None = None
    time_hours: FiniteNumber | None = None
    point: PointAddress | None = None

    @model_validator(mode="after")
    def validate_pin(self) -> Self:
        if sum(value is not None for value in (self.time_hours, self.point, self.parent_id)) > 1:
            raise ValueError("Choose one time, reading or thread.")
        if self.run_id and self.time_hours is None and self.point is None:
            raise ValueError("Choose a time or reading for the run.")
        return self


class NoteRef(ResponseModel):
    id: UUID


class NoteRead(NoteRef):
    run_name: str | None = None
    run_id: UUID | None
    experiment_id: UUID | None
    parent_id: UUID | None
    principal_id: UUID
    actor_name: str
    created_at: datetime
    edited_at: datetime | None
    text: str | None
    time_hours: float | None
    data_source_id: UUID | None
    column_name: str | None
    row_index: int | None
