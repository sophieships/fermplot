"""Content-pinned operator batches for historical scientific unit review."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.catalogue_readiness import Digest


class ObservationReadiness(BaseModel):
    """One observation's classification without its values or private source path."""

    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Literal["measurement", "assay", "assay_projection"]
    observation_id: UUID
    normalized_id: UUID | None
    source_id: UUID | None
    metric_id: UUID
    source_unit_id: UUID | None
    canonical_unit_id: UUID | None
    status: Literal["safe", "repairable", "withheld", "unresolved"]
    action: Literal["preserve", "admit", "contain", "reprocess"]
    reason: str
    source_state: str
    evidence_digest: Digest


class ReadinessBatch(BaseModel):
    """A bounded, reviewable classification for one run and catalogue snapshot."""

    model_config = ConfigDict(extra="forbid", strict=True)
    schema_version: Literal[1]
    workspace_id: UUID
    run_id: UUID | None
    expected_data_revision: str | None = Field(pattern=r"^(0|[1-9][0-9]*)$")
    catalogue_fingerprint: Digest
    plan_digest: Digest
    observations: list[ObservationReadiness] = Field(min_length=1, max_length=1000)

    @field_validator("schema_version", mode="before")
    @classmethod
    def strict_version(cls, value):
        """Reject boolean and string aliases for the manifest schema version."""
        if type(value) is not int:
            raise ValueError("schema_version must be an integer")
        return value

    @model_validator(mode="after")
    def consistent_identity(self):
        """Reject coercible versions, duplicate rows and contradictory run pins."""
        if (self.run_id is None) != (self.expected_data_revision is None):
            raise ValueError("Run identity and revision must be present together")
        identities = [(row.kind, row.observation_id) for row in self.observations]
        if len(identities) != len(set(identities)):
            raise ValueError("Observation identities must be unique")
        return self
