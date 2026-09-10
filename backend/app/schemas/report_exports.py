"""Closed request, status and receipt shapes of report exports."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.artifacts import ArtifactAttribution

ExportFormat = Literal["html", "pdf"]
ExportState = Literal["queued", "running", "succeeded", "failed"]
RendererProfile = Literal["publication-v1"]


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ReportExportCreate(_Closed):
    """Render one frozen publication into one file under one deterministic profile."""

    format: ExportFormat
    renderer_profile: RendererProfile = "publication-v1"


class ReportExportOutputRead(_Closed):
    """The stored file a successful export serves, by digest and provenance."""

    file_id: UUID
    media_type: str
    byte_length: int = Field(ge=1)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    filename: str
    renderer_build: str = Field(pattern=r"^[0-9a-f]{64}$")
    digests: dict[str, str]
    created_at: datetime


class ReportExportRead(_Closed):
    """One export request, its closed state and the file it produced, if any."""

    schema_version: Literal[1] = 1
    id: UUID
    publication_id: UUID
    format: ExportFormat
    renderer_profile: RendererProfile
    manifest_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    state: ExportState
    failure_code: str | None
    attempt_count: int = Field(ge=0, le=3)
    control_revision: int = Field(ge=1)
    requester: ArtifactAttribution
    output: ReportExportOutputRead | None
    created_at: datetime
    finished_at: datetime | None


class ReportExportResultRead(_Closed):
    """Stable reference to the accepted request at the original commit."""

    kind: Literal["report_export"]
    id: UUID
    record_revision: str = Field(pattern=r"^(0|[1-9][0-9]*)$")


class ReportExportReceiptRead(_Closed):
    """Reference-only receipt shared by first execution and retained replay."""

    receipt_id: UUID
    operation: str
    idempotency_key: str
    status_code: int
    committed_at: datetime
    result: ReportExportResultRead
