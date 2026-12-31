"""Persist source-channel and manual observation identities without implicit stream unions."""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID, uuid4

from sqlalchemy import String, func, select
from sqlalchemy.orm import Session

from app.core.layout_profile import column_letters
from app.core.quality import MeasurementQuality
from app.models.domain import Acquisition, AcquisitionSourceSegment, DataSource, Run

CoordinateFrame = Literal["absolute_utc", "source_relative", "sample_collection"]
ChannelKind = Literal["parser_column", "assay_results"]
ASSAY_CHANNEL = "assay_results"
CHANNEL_TOKEN_COLLISION = "channel_token_collision"

type ChannelSeriesKey[RunId: UUID | str] = tuple[
    RunId, UUID, UUID | None, int | None, UUID | None, str | None
]
type SeriesQualityKey = tuple[
    str, UUID, UUID | None, int | None, UUID | None, str | None, MeasurementQuality
]
type SeriesEligibilityKey = tuple[UUID, UUID, UUID | None, str, UUID | None, str | None, str]
type SeriesOrder = tuple[
    UUID, int, UUID, tuple[bool, int | None], tuple[bool, UUID | None], tuple[bool, str | None]
]
type SeriesEligibilityOrder = tuple[
    UUID, int, UUID, str, UUID, tuple[bool, UUID | None], tuple[bool, str | None]
]


def nulls_last[T: UUID | int | str](value: T | None) -> tuple[bool, T | None]:
    """Sort present series coordinates before absent ones."""
    return (value is None, value)


class ChannelTokenCollision(ValueError):
    """A source channel token already names a channel with another descriptor.

    Attributes:
        code: ``channel_token_collision``.
        context: The token and both descriptors.
    """

    code = CHANNEL_TOKEN_COLLISION

    def __init__(
        self,
        channel_key: str,
        stored: dict[str, Any] | None,
        declared: dict[str, Any] | None,
    ) -> None:
        self.context = {
            "channel": channel_key,
            "stored_descriptor": stored,
            "declared_descriptor": declared,
        }
        super().__init__(
            f"Channel token {channel_key!r} already names a channel with another descriptor"
        )


def source_cell_origin(
    source_id: UUID | str, row_index: int, column_name: str, source_row: str | None = None
) -> dict[str, str | int]:
    """Return source coordinates stable across ingestion generations."""
    return {
        "kind": "source_cell",
        **({"cell": f"{column_letters(row_index)}{source_row}"} if source_row is not None else {}),
        "data_source_id": str(source_id),
        "row_index": row_index,
        "column_name": column_name,
    }


def assay_result_origin(
    source_id: UUID | str,
    sample_id: UUID | str,
    measurement_type_id: UUID | str,
    *,
    aliquot: str | None,
    injection: str | None,
    repeat_ordinal: int | None,
) -> dict[str, str | int]:
    """Return the logical origin enforced by the long-assay parser's uniqueness rule."""
    return {
        "kind": "assay_result",
        "data_source_id": str(source_id),
        "sample_id": str(sample_id),
        "measurement_type_id": str(measurement_type_id),
        **{
            key: value
            for key, value in (
                ("aliquot", aliquot),
                ("injection", injection),
                ("repeat_ordinal", repeat_ordinal),
            )
            if value is not None
        },
    }


def ensure_source_segment(
    db: Session,
    source: DataSource,
    *,
    channel_key: str,
    channel_kind: ChannelKind,
    coordinate_frame: CoordinateFrame,
    acquisition_id: UUID | None = None,
    declared_native_origin: dict[str, Any] | None = None,
    column_position: int | None = None,
    time_column_position: int | None = None,
    channel_descriptor: dict[str, Any] | None = None,
) -> AcquisitionSourceSegment:
    """Reuse a source channel or assign it to a new or explicitly declared acquisition.

    An explicit association declares that both segments use the same native coordinates;
    this function never translates, concatenates or rebases the observations.
    ``channel_descriptor`` is the readable identity a hashed channel token stands for;
    a token that already names a channel with another descriptor is refused.

    Raises:
        ChannelTokenCollision: When the stored segment's descriptor differs.
        ValueError: When the channel, frame or mapping is inconsistent.
    """
    if not channel_key or len(channel_key) > 255:
        raise ValueError("An acquisition channel needs a parser token of at most 255 characters")
    if channel_kind not in ("parser_column", "assay_results"):
        raise ValueError("Unsupported acquisition channel kind")
    expected_kind = "assay" if channel_kind == "assay_results" else "timeseries"
    if source.source_kind != expected_kind:
        raise ValueError("Acquisition channel and source kind disagree")
    if coordinate_frame not in ("absolute_utc", "source_relative", "sample_collection"):
        raise ValueError("Unsupported acquisition coordinate frame")
    if (coordinate_frame == "sample_collection") != (channel_kind == "assay_results"):
        raise ValueError("Acquisition channel and coordinate frame disagree")
    if (acquisition_id is None) != (declared_native_origin is None):
        raise ValueError("An explicit acquisition mapping requires its declared native origin")

    existing = db.scalar(
        select(AcquisitionSourceSegment).where(
            AcquisitionSourceSegment.data_source_id == source.id,
            AcquisitionSourceSegment.channel_kind == channel_kind,
            AcquisitionSourceSegment.channel_key == channel_key,
        )
    )
    if existing is not None:
        stored_descriptor = (existing.segment_metadata or {}).get("channel_descriptor")
        if stored_descriptor != channel_descriptor:
            raise ChannelTokenCollision(channel_key, stored_descriptor, channel_descriptor)
        acquisition = db.get(Acquisition, existing.acquisition_id)
        if acquisition is None:
            raise ValueError("Acquisition mapping references a missing stream")
        if acquisition.native_origin["kind"] != coordinate_frame:
            raise ValueError("The stored acquisition has another native coordinate frame")
        if acquisition_id is not None and (
            existing.acquisition_id != acquisition_id
            or acquisition.native_origin != declared_native_origin
        ):
            raise ValueError("A recorded acquisition mapping cannot be reassigned")
        return existing

    if acquisition_id is None:
        native_origin = {"schema_version": 1, "kind": coordinate_frame}
        if coordinate_frame == "source_relative":
            native_origin["data_source_id"] = str(source.id)
        acquisition = Acquisition(
            id=uuid4(),
            workspace_id=source.workspace_id,
            run_id=source.run_id,
            source_kind=source.source_kind,
            native_origin=native_origin,
            identity_status="recorded",
        )
        db.add(acquisition)
        db.flush()
    else:
        acquisition = db.scalar(
            select(Acquisition)
            .where(
                Acquisition.id == acquisition_id,
                Acquisition.workspace_id == source.workspace_id,
                Acquisition.run_id == source.run_id,
                Acquisition.source_kind == source.source_kind,
            )
            .with_for_update(read=True, key_share=True)
        )
        if acquisition is None:
            raise ValueError("Acquisition is outside the source's run or source kind")
        if (
            acquisition.native_origin != declared_native_origin
            or acquisition.native_origin["kind"] != coordinate_frame
        ):
            raise ValueError("The declared segment origin differs from the acquisition")

    metadata = {
        "schema_version": 1,
        "kind": "whole_channel",
        "coordinate_frame": coordinate_frame,
        "parser_version": source.parser_version,
        "timestamp_policy": source.timestamp_policy,
        "interpretation_timezone": source.interpretation_timezone,
    }
    if column_position is not None:
        metadata["column_position"] = column_position
    if time_column_position is not None:
        metadata["time_column_position"] = time_column_position
    if channel_descriptor is not None:
        metadata["channel_descriptor"] = channel_descriptor
    segment = AcquisitionSourceSegment(
        id=uuid4(),
        workspace_id=source.workspace_id,
        run_id=source.run_id,
        acquisition_id=acquisition.id,
        data_source_id=source.id,
        channel_key=channel_key,
        channel_kind=channel_kind,
        mapping_policy="explicit_segment" if acquisition_id is not None else "new_channel",
        segment_metadata=metadata,
    )
    db.add(segment)
    db.flush()
    return segment


def ensure_manual_acquisition(
    db: Session,
    *,
    run: Run,
    measurement_type_id: UUID,
    method: str | None,
) -> Acquisition:
    """Find or create the metric and method set on the caller's locked run."""
    assay_set = {
        "measurement_type_id": str(measurement_type_id),
        "method": db.execute(
            select(func.public.fermplot_manual_assay_method_key(method, type_=String))
        ).scalar_one(),
    }
    existing = db.scalar(
        select(Acquisition).where(
            Acquisition.run_id == run.id,
            Acquisition.native_origin.has_key("assay_set"),
            Acquisition.native_origin["assay_set"] == assay_set,
        )
    )
    if existing is not None:
        return existing
    acquisition = Acquisition(
        id=uuid4(),
        workspace_id=run.workspace_id,
        run_id=run.id,
        source_kind="assay",
        native_origin={"schema_version": 1, "kind": "manual_entry", "assay_set": assay_set},
        identity_status="recorded",
    )
    db.add(acquisition)
    db.flush()
    return acquisition
