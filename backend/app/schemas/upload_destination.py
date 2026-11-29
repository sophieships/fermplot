"""Closed destination input and reference-only acceptance for planned-unit uploads."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.schemas.common import ResponseModel


class UploadDestination(BaseModel):
    """An existing planned unit; an upload cannot create or move design content."""

    model_config = ConfigDict(extra="forbid")
    experiment_id: UUID
    unit_id: UUID


class UploadDestinationAccepted(ResponseModel):
    """Original queue receipt, before any scientific result or binding is published."""

    receipt_id: UUID
    result_kind: Literal["ingestion_job"] = "ingestion_job"
    job_id: UUID
    destination: UploadDestination
    expected_record_revision: str
    expected_context_revision: str


class BoundUploadDestination(BaseModel):
    """Binding identity and experiment revisions published with successful ingestion."""

    experiment_id: UUID
    unit_id: UUID
    binding_id: UUID
    receipt_id: UUID
    record_revision: str
    context_revision: str
