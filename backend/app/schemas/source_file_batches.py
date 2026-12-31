"""A batch of staged files read under one approved revision, and what became of each file."""

from typing import Literal, Self
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from app.core.timezone import validate_iana_timezone
from app.schemas.common import Closed, CommandReceiptRead
from app.schemas.source_file_split import ETAG_CHARS, RUN_NAME_CHARS, SplitRunRead
from app.schemas.source_files import TIMEZONE_CHARS
from app.schemas.upload_destination import UploadDestination

BATCH_ROWS_MAX = 1000
BATCH_BODY_BYTES = 1024 * 1024
BatchFileStatus = Literal["pending", "ingesting", "ingested", "failed", "skipped"]


class BatchRow(Closed):
    """One staged file, the zone of its naive times, and the one place it is read into.

    A row that names no place is skipped when its file is a duplicate, else refused.
    """

    source_file_id: UUID
    run_id: UUID | None = None
    destination: UploadDestination | None = None
    new_run_name: str | None = Field(default=None, max_length=RUN_NAME_CHARS)
    timezone: str | None = Field(default=None, min_length=1, max_length=TIMEZONE_CHARS)

    @model_validator(mode="after")
    def _one_place(self) -> Self:
        named = [self.run_id, self.destination, self.new_run_name]
        if sum(place is not None for place in named) > 1:
            raise ValueError("a row names at most one of run_id, destination and new_run_name")
        return self

    @field_validator("timezone")
    @classmethod
    def _zone(cls, value: str | None) -> str | None:
        if value is not None:
            validate_iana_timezone(value)
        return value


class SourceFileBatchRequest(Closed):
    """The approved revision every file is read under, and each file's row.

    ``experiment_etags`` holds the current ETag of every study a row's planned unit is in.
    """

    source_profile_revision_id: UUID
    rows: list[BatchRow] = Field(min_length=1)
    experiment_etags: dict[UUID, str] = Field(default_factory=dict)

    @field_validator("experiment_etags")
    @classmethod
    def _etags(cls, value: dict[UUID, str]) -> dict[UUID, str]:
        if len(value) > BATCH_ROWS_MAX or any(len(tag) > ETAG_CHARS for tag in value.values()):
            raise ValueError("experiment_etags names more studies, or longer tags, than allowed")
        return value


class SourceFileBatchResultRead(Closed):
    """The batch the command planned, which its outcome read names."""

    kind: Literal["source_file_batch"]
    id: UUID


class SourceFileBatchReceiptRead(CommandReceiptRead[SourceFileBatchResultRead], Closed):
    """The receipt of a batch, whose result id is the batch's."""


class BatchReasonDetailRead(Closed):
    """Why a file was skipped or failed: its code, and for a failed job the cell it names."""

    code: str
    message: str | None
    row: int | None
    column: str | None
    cell: str | None


class BatchFileRead(Closed):
    """One file of a batch: where it goes, its status, its run and job, and why it stopped."""

    position: int
    source_file_id: UUID
    filename: str
    run_id: UUID | None
    destination: UploadDestination | None
    new_run_name: str | None
    timezone: str | None
    status: BatchFileStatus
    run: SplitRunRead | None
    job_id: UUID | None
    reason: BatchReasonDetailRead | None
    omitted_readings: int = Field(default=0, ge=0, exclude_if=lambda v: not v)
    excel_time_rows: tuple[int, int] | None = Field(default=None, exclude_if=lambda v: v is None)


class BatchReasonRead(Closed):
    """One reason files were skipped or failed, and how many."""

    status: Literal["failed", "skipped"]
    code: str
    count: int


class SourceFileBatchRead(Closed):
    """A batch's files in row order, a count per status, and reasons, most frequent first."""

    id: UUID
    source_profile_revision_id: UUID
    pending: int
    ingesting: int
    ingested: int
    failed: int
    skipped: int
    reasons: list[BatchReasonRead]
    files: list[BatchFileRead]
