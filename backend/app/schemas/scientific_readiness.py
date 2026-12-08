"""Content-pinned operator batches for historical scientific unit review."""

from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.common import Digest, Revision


class ObservationReadiness(BaseModel):
    """One observation's classification without its values or private source path.

    A measurement is the source cell (``source_id``, ``column_name``, ``row_index``) of the
    generation ``ingestion_job_id`` stored. An assay is ``observation_id``.
    """

    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Literal["measurement", "assay", "assay_projection"]
    observation_id: UUID | None
    ingestion_job_id: UUID | None
    source_id: UUID | None
    column_name: str | None
    row_index: int | None = Field(ge=0)
    metric_id: UUID
    source_unit_id: UUID | None
    canonical_unit_id: UUID | None
    status: Literal["safe", "repairable", "withheld", "unresolved"]
    action: Literal["preserve", "admit", "contain", "reprocess"]
    reason: str
    source_state: str
    evidence_digest: Digest

    @property
    def identity(
        self,
    ) -> tuple[
        Literal["measurement", "assay", "assay_projection"],
        UUID | None,
        UUID | None,
        str | None,
        int | None,
    ]:
        """Return what tells this observation from every other one of its kind."""
        return (self.kind, self.observation_id, self.source_id, self.column_name, self.row_index)

    @model_validator(mode="after")
    def one_identity(self) -> Self:
        """Require a stored source cell for a measurement and a result id for an assay."""
        cell = (self.ingestion_job_id, self.column_name, self.row_index)
        if self.kind == "measurement":
            if self.observation_id is not None or self.source_id is None or None in cell:
                raise ValueError("A measurement is identified by its stored source cell")
        elif self.observation_id is None or any(part is not None for part in cell):
            raise ValueError("An assay is identified by its result id")
        return self


class ReadinessBatch(BaseModel):
    """A bounded, reviewable classification for one run and catalogue snapshot."""

    model_config = ConfigDict(extra="forbid", strict=True)
    schema_version: Literal[2]
    workspace_id: UUID
    run_id: UUID
    expected_data_revision: Revision
    catalogue_fingerprint: Digest
    plan_digest: Digest
    observations: list[ObservationReadiness] = Field(min_length=1, max_length=1000)

    @field_validator("schema_version", mode="before")
    @classmethod
    def strict_version(cls, value: object) -> int:
        """Reject boolean and string aliases for the manifest schema version."""
        if type(value) is not int:
            raise ValueError("schema_version must be an integer")
        return value

    @model_validator(mode="after")
    def distinct_observations(self) -> Self:
        """Reject a batch that names one observation twice."""
        identities = [row.identity for row in self.observations]
        if len(identities) != len(set(identities)):
            raise ValueError("Observation identities must be unique")
        return self
