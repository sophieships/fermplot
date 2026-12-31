"""The displayed table is a client snapshot, separate from the server's scientific reads."""

from typing import Annotated, Self

from pydantic import Field, FiniteFloat, model_validator

from app.schemas.common import ClosedStrict
from app.schemas.runs import RunComparisonRequest

Cell = Annotated[str, Field(max_length=2048)] | FiniteFloat | None


class MeetingSheet(ClosedStrict):
    headers: list[Annotated[str, Field(max_length=512)]] = Field(min_length=1, max_length=512)
    rows: list[Annotated[list[Cell], Field(max_length=512)]] = Field(min_length=1, max_length=500)
    run_ids: list[str] = Field(min_length=1, max_length=500)


class ComparisonWorkbook(ClosedStrict):
    comparison: RunComparisonRequest
    meeting: MeetingSheet

    @model_validator(mode="after")
    def _selected_rows(self) -> Self:
        if self.comparison.group_by != "run" or (
            sorted(self.meeting.run_ids) != sorted(self.comparison.run_ids)
            or len(self.meeting.rows) != len(self.meeting.run_ids)
            or any(len(row) != len(self.meeting.headers) for row in self.meeting.rows)
        ):
            raise ValueError("Include one complete row per selected run.")
        return self
