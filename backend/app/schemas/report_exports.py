"""Closed request, status and receipt shapes of report exports."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field

from app.schemas.artifacts import ArtifactAttribution

from app.schemas.common import Closed, CommandReceiptRead, Digest, Revision

ExportFormat = Literal["html", "pdf"]
ExportState = Literal["queued", "running", "succeeded", "failed"]
RendererProfile = Literal["publication-v1"]
EXPORT_PAGE_MAX = 100


class ReportExportCreate(Closed):
    """Render one frozen publication into one file under one deterministic profile."""

    format: ExportFormat
    renderer_profile: RendererProfile = "publication-v1"


class ReportExportOutputRead(Closed):
    """The stored file a successful export serves, by digest and provenance."""

    file_id: UUID
    media_type: str
    byte_length: int = Field(ge=1)
    sha256: Digest
    filename: str
    renderer_build: Digest
    digests: dict[str, str]
    created_at: datetime


class ReportExportRead(Closed):
    """One export request, its closed state and the file it produced, if any."""

    schema_version: Literal[1] = 1
    id: UUID
    publication_id: UUID
    format: ExportFormat
    renderer_profile: RendererProfile
    manifest_hash: Digest
    state: ExportState
    failure_code: str | None
    attempt_count: int = Field(ge=0, le=3)
    control_revision: int = Field(ge=1)
    requester: ArtifactAttribution
    output: ReportExportOutputRead | None
    created_at: datetime
    finished_at: datetime | None


class ReportExportPage(Closed):
    """One page of a publication's exports newest first with a stable scoped cursor."""

    schema_version: Literal[1] = 1
    items: list[ReportExportRead]
    next_cursor: str | None


class ReportExportResultRead(Closed):
    """Stable reference to the accepted request at the original commit."""

    kind: Literal["report_export"]
    id: UUID
    record_revision: Revision


class ReportExportReceiptRead(CommandReceiptRead[ReportExportResultRead], Closed):
    """Reference-only receipt shared by first execution and retained replay."""
