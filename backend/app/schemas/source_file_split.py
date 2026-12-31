"""The series a staged file holds, its split into runs, and what became of each series."""

from typing import Any, Literal, Self
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from app.core.ingestion_status import IngestionJobStatus
from app.core.timezone import validate_iana_timezone
from app.schemas.common import Closed, CommandReceiptRead
from app.schemas.source_files import PREVIEW_BODY_BYTES, TIMEZONE_CHARS
from app.schemas.upload_destination import UploadDestination

SPLIT_ROWS_MAX = 96
SPLIT_SERIES_CHARS = 255
RUN_NAME_CHARS = 255
SPLIT_BODY_BYTES = PREVIEW_BODY_BYTES + 128 * 1024
ETAG_CHARS = 200


class SplitRow(Closed):
    """One series and the one place it is read into: a run, a planned unit or a new run."""

    series: str = Field(min_length=1, max_length=SPLIT_SERIES_CHARS)
    run_id: UUID | None = None
    destination: UploadDestination | None = None
    new_run_name: str | None = Field(default=None, max_length=RUN_NAME_CHARS)

    @model_validator(mode="after")
    def _one_place(self) -> Self:
        named = [self.run_id, self.destination, self.new_run_name]
        if sum(place is not None for place in named) != 1:
            raise ValueError("a row names exactly one of run_id, destination and new_run_name")
        return self


class SourceFileSplitRequest(Closed):
    """The layout, the zone of naive times, and where each series goes.

    The layout is exactly one of ``layout_profile``, a profile that selects no series, and
    ``source_profile_revision_id``, an approved revision whose layout is read with its own
    series selection dropped. ``experiment_etags`` holds the current ETag of every study a
    row's planned unit is in.
    """

    layout_profile: dict[str, Any] | None = None
    source_profile_revision_id: UUID | None = None
    timezone: str | None = Field(default=None, min_length=1, max_length=TIMEZONE_CHARS)
    rows: list[SplitRow] = Field(min_length=1)
    experiment_etags: dict[UUID, str] = Field(default_factory=dict)

    @field_validator("timezone")
    @classmethod
    def _zone(cls, value: str | None) -> str | None:
        if value is not None:
            validate_iana_timezone(value)
        return value

    @field_validator("experiment_etags")
    @classmethod
    def _etags(cls, value: dict[UUID, str]) -> dict[UUID, str]:
        if len(value) > SPLIT_ROWS_MAX or any(len(tag) > ETAG_CHARS for tag in value.values()):
            raise ValueError("experiment_etags names more studies, or longer tags, than allowed")
        return value


class SourceFileSplitResultRead(Closed):
    """The split the command made, which its outcome read names."""

    kind: Literal["source_file_split"]
    id: UUID


class SourceFileSplitReceiptRead(CommandReceiptRead[SourceFileSplitResultRead], Closed):
    """The receipt of a split, whose result id is the split's."""


class SplitRunRead(Closed):
    """The run a series is read into."""

    id: UUID
    name: str


class SplitFailureRead(Closed):
    """Why a series' latest job failed: its code and the public cause, naming the cell."""

    code: str
    message: str


class SplitSeriesRead(Closed):
    """One series of a split: its run, source, latest ingestion job and why it failed."""

    position: int
    series: str
    run: SplitRunRead
    data_source_id: UUID
    job_id: UUID
    status: IngestionJobStatus
    destination: UploadDestination | None
    failure: SplitFailureRead | None
    omitted_readings: int = Field(default=0, ge=0, exclude_if=lambda v: not v)


class SplitFailureGroupRead(Closed):
    """One failure code, how many series it failed, and their labels in row order."""

    code: str
    count: int
    series: list[str]


class SourceFileSplitRead(Closed):
    """A split's series in row order, how many still ingest, and their failures by code."""

    id: UUID
    uploaded_file_id: UUID | None
    filename: str | None
    active: int
    series: list[SplitSeriesRead]
    failures: list[SplitFailureGroupRead]
    excel_time_rows: tuple[int, int] | None = Field(default=None, exclude_if=lambda v: v is None)
