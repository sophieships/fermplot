"""Acquisition and observation identities carried by scientific read snapshots."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import ConfigDict, Field, model_validator

from app.core.assay_rows import MAX_REPEAT_ORDINAL, REPEAT_LABEL_LIMIT
from app.core.digests import ASCII_COMPACT, canonical_digest
from app.schemas.common import Closed, Digest, FiniteFloat, JsonInteger, ResponseModel

SERIES_REPRESENTATION = "acquisition-v1"
SeriesRepresentation = Literal["acquisition-v1"]
SeriesFrame = Literal["anchor_relative", "run_relative", "absolute"]
TerminalGapReason = Literal["source_unavailable"]
SeriesGapReason = Literal["cadence", "source_unavailable"]
EventKindCode = Annotated[str, Field(min_length=1, max_length=120)]
EventOccurrence = (
    Literal[
        "first",
        "second",
        "third",
        "fourth",
        "fifth",
        "sixth",
        "seventh",
        "eighth",
        "ninth",
        "tenth",
        "last",
    ]
    | JsonInteger[Annotated[int, Field(strict=True, ge=11, le=999_999_999)]]
)


class SeriesSummary(Closed):
    """Aggregates of all eligible numeric readings of one series in the selected window."""

    last: FiniteFloat | None
    min: FiniteFloat
    max: FiniteFloat
    mean: FiniteFloat
    last_tie_count: int = Field(ge=1)
    hours_basis: Literal["first_sample", "anchor"] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    first_hours: FiniteFloat | None = Field(default=None, exclude_if=lambda v: v is None)
    last_hours: FiniteFloat | None = Field(default=None, exclude_if=lambda v: v is None)
    min_hours: FiniteFloat | None = Field(default=None, exclude_if=lambda v: v is None)
    max_hours: FiniteFloat | None = Field(default=None, exclude_if=lambda v: v is None)


class EventAnchorResolution(Closed):
    """The result of resolving one event anchor for one compared run."""

    run_id: UUID
    event_type: str
    status: Literal["found", "missing", "missing_timestamp"]
    event_id: UUID | None
    event_ts_utc: datetime | None
    label: str | None = Field(default=None, exclude_if=lambda value: value is None)


class EventAlignment(Closed):
    """The event selection rule and its outcome for each run, in cohort order."""

    rule: Literal["earliest_timed_event", "event_kind_occurrence"]
    anchors: list[EventAnchorResolution]
    event_kind: str | None = Field(default=None, exclude_if=lambda value: value is None)
    occurrence: EventOccurrence | None = Field(default=None, exclude_if=lambda value: value is None)
    label: str | None = Field(default=None, exclude_if=lambda value: value is None)


class AbsoluteOrigin(Closed):
    """An acquisition whose source supplied absolute instants."""

    schema_version: Literal[1]
    kind: Literal["absolute_utc"]


class RelativeOrigin(Closed):
    """Relative coordinates belonging to the acquisition's originating source."""

    schema_version: Literal[1]
    kind: Literal["source_relative"]
    data_source_id: UUID


class CollectionOrigin(Closed):
    """Assay observations located by their physical samples."""

    schema_version: Literal[1]
    kind: Literal["sample_collection"]


class ManualAssaySet(Closed):
    """The metric and method that identify a run's manual assay acquisition."""

    measurement_type_id: UUID
    method: str


class ManualOrigin(Closed):
    """The identity of a manual assay set or a historical individual entry."""

    schema_version: Literal[1]
    kind: Literal["manual_entry"]
    entry_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)
    assay_set: ManualAssaySet | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def _one_identity(self) -> "ManualOrigin":
        if (self.entry_id is None) == (self.assay_set is None):
            raise ValueError("A manual origin requires exactly one entry or assay set identity")
        return self


NativeOrigin = Annotated[
    AbsoluteOrigin | RelativeOrigin | CollectionOrigin | ManualOrigin,
    Field(discriminator="kind"),
]


class SourceCellOrigin(Closed):
    """A parser row and channel within one retained source."""

    kind: Literal["source_cell"]
    data_source_id: UUID
    row_index: int = Field(ge=0)
    cell: str | None = Field(default=None, exclude_if=lambda value: value is None)
    column_name: str = Field(min_length=1)


class AssayObservationOrigin(Closed):
    """The source, sample, metric and any repeat identity proved by an assay import."""

    kind: Literal["assay_result"]
    data_source_id: UUID
    sample_id: UUID
    measurement_type_id: UUID
    aliquot: str | None = Field(
        default=None,
        min_length=1,
        max_length=REPEAT_LABEL_LIMIT,
        exclude_if=lambda value: value is None,
    )
    injection: str | None = Field(
        default=None,
        min_length=1,
        max_length=REPEAT_LABEL_LIMIT,
        exclude_if=lambda value: value is None,
    )
    repeat_ordinal: int | None = Field(
        default=None, ge=1, le=MAX_REPEAT_ORDINAL, exclude_if=lambda value: value is None
    )


class ManualObservationOrigin(Closed):
    """A stable manual entry independent of generated measurement IDs."""

    kind: Literal["manual_entry"]
    entry_id: UUID


ObservationOrigin = Annotated[
    SourceCellOrigin | AssayObservationOrigin | ManualObservationOrigin,
    Field(discriminator="kind"),
]


class SourceEvidence(Closed):
    """One retained source the saved series was parsed from, with its frozen digest.

    Only source-backed observations pin a source. A manually entered point carries its
    own ``manual_entry`` origin and its entry identity instead, which is the whole of
    what a manual observation can be verified against.
    """

    data_source_id: UUID
    sha256: Digest


class AcquisitionRead(ResponseModel):
    """Recorded acquisition evidence; identity does not assert unit eligibility."""

    model_config = ConfigDict(extra="forbid", frozen=True, from_attributes=True)
    id: UUID
    run_id: UUID
    source_kind: Literal["timeseries", "assay"]
    identity_status: Literal["recorded"]
    native_origin: NativeOrigin
    instrument_label: str | None = None
    channel_label: str | None = None
    technical_replicate_label: str | None = None


class SeriesView(Closed, ResponseModel):
    """The exact coordinate transform consumed by a returned series."""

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


class SeriesDescriptor(Closed):
    """Snapshot identity for one acquisition, metric meaning, unit and coordinate view."""

    acquisition: AcquisitionRead
    metric_id: UUID | None
    metric_version: int | None
    reported_segment_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)
    unit_id: UUID | None
    unit_symbol: str | None
    method: str | None
    basis: str | None
    catalog_fingerprint: Digest
    view: SeriesView

    def series_id(self) -> str:
        """Hash scientific identity without making descriptive acquisition labels keys."""
        identity = self.model_dump(
            mode="json",
            exclude={
                "acquisition": {"instrument_label", "channel_label", "technical_replicate_label"},
            },
        )
        return f"{SERIES_REPRESENTATION}:{canonical_digest(identity, ASCII_COMPACT)}"
