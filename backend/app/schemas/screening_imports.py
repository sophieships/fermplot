"""Closed request and reference-only response shapes for screening plate imports."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.core.quality import MeasurementQuality
from app.schemas.common import Closed, Digest, Revision
from app.core.study_limits import SCREENING_LIMITS

ScreeningModeName = Literal["culture_endpoint:v1", "sample_assay:v1"]
PlateFormatName = Literal["96", "384"]
ScreeningRevision = Annotated[Revision, Field(pattern=r"^(0|[1-9][0-9]{0,18})$")]


class ScreeningColumnInput(BaseModel):
    """One mapped metric column, bound to catalogue identities the file cannot create."""

    model_config = ConfigDict(extra="forbid", strict=True)
    column: str = Field(min_length=1, max_length=120)
    measurement_type_id: UUID
    unit_id: UUID | None = None


class _MappingBase(BaseModel):
    """Fields both import modes share."""

    model_config = ConfigDict(extra="forbid", strict=True)
    plate_format: PlateFormatName
    columns: list[ScreeningColumnInput] = Field(
        min_length=1, max_length=SCREENING_LIMITS["mapped_metrics"]
    )
    timezone: str | None = Field(default=None, max_length=64)
    method: str | None = Field(default=None, max_length=100)
    quality: MeasurementQuality = "good"


class CultureMappingInput(_MappingBase):
    """A mapping that declares one independent culture execution per row."""

    mode: Literal["culture_endpoint:v1"]


class AssayMappingInput(_MappingBase):
    """A mapping that declares one technical assay acquisition of an existing sample."""

    mode: Literal["sample_assay:v1"]


ScreeningMappingInput = Annotated[
    CultureMappingInput | AssayMappingInput, Field(discriminator="mode")
]


class ScreeningCommitRequest(BaseModel):
    """Everything a commit must repeat about the preview it is admitting."""

    model_config = ConfigDict(extra="forbid", strict=True)
    mode: ScreeningModeName
    manifest_digest: Digest
    expected_record_revision: ScreeningRevision
    expected_context_revision: ScreeningRevision


class ScreeningProblemRead(Closed):
    """One reason the file cannot be committed."""

    code: str
    message: str
    row: int | None = None
    column: str | None = None
    value: str | None = None


class PlateCellRead(Closed):
    """One named culture position and what the study currently holds there."""

    plate_key: str
    well: str
    state: Literal[
        "unoccupied", "planned_unexecuted", "executed_no_result", "executed_with_result"
    ]
    unit_id: UUID | None = None
    run_id: UUID | None = None


class ScreeningPreviewRead(Closed):
    """What one preview found, and the identities a commit must name.

    ``batch_id`` is absent when the file yielded no importable row, so there is nothing
    a commit could admit.
    """

    batch_id: UUID | None
    experiment_id: UUID
    mode: ScreeningModeName
    plate_format: PlateFormatName
    parser_version: str
    state: Literal["previewed", "queued", "running", "published", "failed"] | None
    file_sha256: Digest
    byte_length: int
    mapping_digest: Digest
    manifest_digest: Digest
    row_count: int
    mapped_metric_count: int
    problem_total: int
    problems: list[ScreeningProblemRead]
    plate: list[PlateCellRead]
    expected_record_revision: ScreeningRevision
    expected_context_revision: ScreeningRevision
    expires_at: datetime | None
    etag: str | None


class ScreeningBatchRead(Closed):
    """Durable state of one import batch, without its file or its rows."""

    id: UUID
    experiment_id: UUID
    mode: ScreeningModeName
    plate_format: PlateFormatName
    parser_version: str
    state: Literal["previewed", "queued", "running", "published", "failed"]
    file_sha256: Digest
    byte_length: int
    mapping_digest: Digest
    manifest_digest: Digest
    result_digest: Digest | None
    row_count: int
    mapped_metric_count: int
    problem_count: int
    failure_code: str | None
    failure_detail: dict | None
    control_revision: ScreeningRevision
    etag: str
    expires_at: datetime
    created_at: datetime
    committed_at: datetime | None
    published_at: datetime | None


class ScreeningResultRead(Closed):
    """The immutable manifest one published batch produced."""

    batch_id: UUID
    result_digest: Digest
    published_at: datetime
    manifest: dict
