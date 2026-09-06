"""Bounded, explicit selections in current and historical study exports."""

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.experiments import Revision


class ExperimentExportSource(BaseModel):
    """Revision identity of current context or one immutable completion milestone."""

    kind: Literal["current", "completion_snapshot"]
    experiment_id: UUID
    record_revision: Revision
    context_revision: Revision
    completion_snapshot_id: UUID | None = None


class ExperimentExportSelection(BaseModel):
    """Full cohort size and exact included units so a page cannot imply completeness."""

    mode: Literal["page", "explicit"]
    unit_ids: list[UUID]
    total_units: int = Field(ge=0)
    selected_units: int = Field(ge=0, le=200)
    limit: int = Field(ge=1, le=200)
    offset: int = Field(ge=0)
    has_more: bool
    include_retired: bool


class ExperimentExportManifest(BaseModel):
    """Portable selected planning context and explicit scientific response availability."""

    schema_version: Literal[1] = 1
    representation: Literal["experiment_design"] = "experiment_design"
    source: ExperimentExportSource
    selection: ExperimentExportSelection
    context: dict[str, Any]
    response_manifest: dict[str, Any]
    completion: dict[str, Any] | None = None
