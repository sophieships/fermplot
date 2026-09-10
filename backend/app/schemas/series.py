"""Acquisition and observation identities carried by scientific read snapshots."""

import hashlib
import json
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

SERIES_REPRESENTATION = "acquisition-v1"
SeriesRepresentation = Literal["acquisition-v1"]
SeriesFrame = Literal["anchor_relative", "run_relative", "absolute"]


class AbsoluteOrigin(BaseModel):
    """An acquisition whose source supplied absolute instants."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal[1]
    kind: Literal["absolute_utc"]


class RelativeOrigin(BaseModel):
    """Relative coordinates belonging to the acquisition's originating source."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal[1]
    kind: Literal["source_relative"]
    data_source_id: UUID


class CollectionOrigin(BaseModel):
    """Assay observations located by their physical samples."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal[1]
    kind: Literal["sample_collection"]


class ManualOrigin(BaseModel):
    """One manual assay entry without a fabricated source file."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal[1]
    kind: Literal["manual_entry"]
    entry_id: UUID


NativeOrigin = Annotated[
    AbsoluteOrigin | RelativeOrigin | CollectionOrigin | ManualOrigin,
    Field(discriminator="kind"),
]


class SourceCellOrigin(BaseModel):
    """A parser row and channel within one retained source."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: Literal["source_cell"]
    data_source_id: UUID
    row_index: int = Field(ge=0)
    column_name: str = Field(min_length=1)


class AssayObservationOrigin(BaseModel):
    """The source/sample/metric tuple proved by a historical or long-assay import."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: Literal["assay_result"]
    data_source_id: UUID
    sample_id: UUID
    measurement_type_id: UUID


class ManualObservationOrigin(BaseModel):
    """A stable manual entry independent of generated measurement IDs."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: Literal["manual_entry"]
    entry_id: UUID


ObservationOrigin = Annotated[
    SourceCellOrigin | AssayObservationOrigin | ManualObservationOrigin,
    Field(discriminator="kind"),
]


class AcquisitionRead(BaseModel):
    """Recorded acquisition evidence; identity does not assert unit eligibility."""

    model_config = ConfigDict(extra="forbid", frozen=True, from_attributes=True)
    id: UUID
    run_id: UUID
    source_kind: Literal["timeseries", "assay"]
    identity_status: Literal["recorded", "legacy_proven"]
    native_origin: NativeOrigin
    instrument_label: str | None = None
    channel_label: str | None = None
    technical_replicate_label: str | None = None


class SeriesView(BaseModel):
    """The exact coordinate transform consumed by a returned series."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    frame: SeriesFrame
    run_origin_ts_utc: datetime | None = None
    run_origin_kind: str | None = None
    anchor_event_id: UUID | None = None
    anchor_event_type: str | None = None
    anchor_ts_utc: datetime | None = None

    @model_validator(mode="after")
    def _validate_anchor(self) -> "SeriesView":
        anchor_fields = (self.anchor_event_id, self.anchor_event_type, self.anchor_ts_utc)
        if self.frame == "anchor_relative":
            if any(value is None for value in anchor_fields):
                raise ValueError("An anchor-relative view requires the selected event and instant")
        elif any(value is not None for value in anchor_fields):
            raise ValueError("Only an anchor-relative view carries an anchor transform")
        return self


class SeriesDescriptor(BaseModel):
    """Snapshot identity for one acquisition, metric meaning, unit and coordinate view."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    acquisition: AcquisitionRead
    metric_id: UUID
    metric_version: int | None
    unit_id: UUID | None
    unit_symbol: str | None
    method: str | None
    basis: str | None
    catalog_fingerprint: str = Field(pattern="^[0-9a-f]{64}$")
    view: SeriesView

    def series_id(self) -> str:
        """Hash scientific identity without making descriptive acquisition labels keys."""
        identity = self.model_dump(
            mode="json",
            exclude={
                "acquisition": {"instrument_label", "channel_label", "technical_replicate_label"},
            },
        )
        encoded = json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
        return f"{SERIES_REPRESENTATION}:{hashlib.sha256(encoded).hexdigest()}"
