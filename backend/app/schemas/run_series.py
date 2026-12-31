"""Wire types for the live run-data and comparison series."""

from datetime import datetime
from typing import TYPE_CHECKING, Annotated, Literal, Self
from uuid import UUID

from pydantic import ConfigDict, Field, computed_field, model_validator

from app.core.quality import MeasurementQuality
from app.schemas.choice_coverage import NotAChoice
from app.schemas.common import FiniteFloat, ResponseModel, allow_omitted_response_fields
from app.schemas.ph_calibration import ReadingNotes
from app.schemas.samples import CanonicalStatus
from app.schemas.series import (
    ObservationOrigin,
    SeriesDescriptor,
    SeriesGapReason,
    SeriesSummary,
    TerminalGapReason,
)

LIVE_SERIES_REPRESENTATION = "acquisition-v2"
LiveSeriesRepresentation = Literal["acquisition-v2"]
RunComparisonSeriesFrame = Literal["anchor_relative", "run_relative", "absolute"]


class RunAssayPlotGroup(ResponseModel):
    """Columns for independent assay results sharing one plot descriptor."""

    descriptor: SeriesDescriptor
    acquisition_id: UUID
    metric_code: str
    metric_display_name: str
    canonical_status: CanonicalStatus
    unit_symbol: str | None
    model_config = ConfigDict(
        json_schema_extra=allow_omitted_response_fields("display_only_reason")
    )
    display_only_reason: str | None = Field(default=None, exclude_if=lambda reason: reason is None)
    positions: list[int]
    ids: list[UUID]
    sample_ids: list[UUID]
    observation_origins: list[ObservationOrigin | None]
    reported_values: list[FiniteFloat | None]
    canonical_values: list[FiniteFloat | None]
    qualities: list[MeasurementQuality]
    censoring: list[Literal["left", "right"] | None]


class DescribedSeries(ResponseModel):
    """A series whose identifiers come from its descriptor."""

    descriptor: SeriesDescriptor
    reading_notes: Annotated[
        ReadingNotes, NotAChoice("Reports advisory evidence by returned point index.")
    ] = Field(default_factory=dict, exclude_if=lambda notes: not notes)

    @computed_field
    @property
    def series_id(self) -> str:
        """Identify the acquisition and complete scientific view of this sequence."""
        return self.descriptor.series_id()

    @computed_field
    @property
    def acquisition_id(self) -> UUID:
        """Expose the acquisition independently of its opaque series key."""
        return self.descriptor.acquisition.id


class SourceCellOriginColumn(ResponseModel):
    """Source-cell origins with one source, one column and signed row steps."""

    kind: Literal["source_cell"]
    data_source_id: UUID
    column_name: str = Field(min_length=1)
    row_steps: list[int]


SeriesOrigins = SourceCellOriginColumn | list[ObservationOrigin]


def _validate_series_columns(series: "RunDataVariable | RunComparisonSeries") -> None:
    """Refuse columns of unequal length, unsorted times or counts that contradict them."""
    length = len(series.times)
    origins = series.observation_origins
    for name, column in (
        ("observation_origins", origins if isinstance(origins, list) else origins.row_steps),
        ("values", series.values),
        ("qualities", series.qualities),
    ):
        if isinstance(column, list) and len(column) != length:
            raise ValueError(f"times and {name} must have the same length")
    if series.times != sorted(series.times):
        raise ValueError("times must be sorted in ascending order")
    if series.original_point_count < length:
        raise ValueError("original_point_count cannot be smaller than the returned points")
    if series.downsampled != (series.original_point_count > length):
        raise ValueError("downsampled must reflect original_point_count against times")


class RunDataVariable(DescribedSeries):
    """Sparse time series data for a single variable within a run."""

    model_config = ConfigDict(
        json_schema_extra=allow_omitted_response_fields("display_only_reason")
    )
    display_only_reason: str | None = Field(default=None, exclude_if=lambda reason: reason is None)
    variable_name: str
    variable_display_name: str
    unit: str | None = None
    observation_origins: SeriesOrigins
    times: list[FiniteFloat]
    values: list[FiniteFloat | None]
    qualities: MeasurementQuality | list[MeasurementQuality]
    median_interval_hours: FiniteFloat | None
    breaks: list[tuple[int, SeriesGapReason]]
    terminal_gap_reason: TerminalGapReason | None = None
    original_point_count: int
    downsampled: bool = False

    @model_validator(mode="after")
    def _validate_series_lengths(self) -> "RunDataVariable":
        _validate_series_columns(self)
        indexes = [index for index, _ in self.breaks]
        if indexes != sorted(set(indexes)) or any(
            not 0 <= index < len(self.times) - 1 for index in indexes
        ):
            raise ValueError("breaks must use increasing indexes before the last point")
        return self


class FramedSeries(DescribedSeries):
    """Validate the coordinate frame shared by channel and assay comparisons."""

    if TYPE_CHECKING:
        # The subclasses declare these fields to preserve channel wire order.
        frame: RunComparisonSeriesFrame
        anchor_event_type: str | None

    @model_validator(mode="after")
    def _validate_frame(self) -> Self:
        if (
            self.descriptor.view.frame != self.frame
            or self.descriptor.view.anchor_event_type != self.anchor_event_type
        ):
            raise ValueError("Series frame fields must agree with its view descriptor")
        if (self.frame == "anchor_relative") != (self.anchor_event_type is not None):
            raise ValueError("anchor_event_type is set when and only when frame is anchor_relative")
        return self


class RunComparisonSeries(FramedSeries):
    """Sparse measurements for one run and one metric, in a single coordinate frame."""

    model_config = ConfigDict(
        json_schema_extra=allow_omitted_response_fields("source_display_name")
    )

    source_display_name: str | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Uploaded filename and worksheet name, when available, of the source clock.",
    )
    run_id: str
    variable_name: str
    variable_display_name: str
    unit: str | None = None
    observation_origins: SeriesOrigins
    times: list[FiniteFloat]
    source_time_hours: list[FiniteFloat]
    timestamps: list[datetime | None]
    values: list[FiniteFloat]
    qualities: list[MeasurementQuality]
    summary: SeriesSummary | None
    median_interval_hours: FiniteFloat | None
    gap_after: list[bool]
    original_point_count: int
    downsampled: bool = False
    frame: RunComparisonSeriesFrame
    anchor_event_type: str | None = None

    @model_validator(mode="after")
    def _validate_columns(self) -> "RunComparisonSeries":
        _validate_series_columns(self)
        for name in ("timestamps", "source_time_hours", "gap_after"):
            if len(getattr(self, name)) != len(self.times):
                raise ValueError(f"times and {name} must have the same length")
        return self


class RunComparisonAssaySeries(FramedSeries):
    """Canonical assay values and their sample coordinates in one comparison frame."""

    run_id: str
    variable_name: str
    variable_display_name: str
    unit: str | None = None
    sample_ids: list[UUID]
    sample_codes: list[str]
    sample_names: list[str | None]
    observation_origins: list[ObservationOrigin]
    times: list[FiniteFloat | None]
    source_time_hours: list[FiniteFloat | None]
    timestamps: list[datetime | None]
    values: list[FiniteFloat]
    qualities: list[MeasurementQuality]
    summary: SeriesSummary | None
    median_interval_hours: FiniteFloat | None
    original_point_count: int
    downsampled: bool = False
    frame: RunComparisonSeriesFrame
    anchor_event_type: str | None = None

    @model_validator(mode="after")
    def _validate_columns(self) -> Self:
        length = len(self.times)
        for name in (
            "sample_ids",
            "sample_codes",
            "sample_names",
            "observation_origins",
            "source_time_hours",
            "timestamps",
            "values",
            "qualities",
        ):
            if len(getattr(self, name)) != length:
                raise ValueError(f"times and {name} must have the same length")
        if self.frame == "anchor_relative" and None in self.timestamps:
            raise ValueError("anchor_relative assay points require timestamps")
        x = self.timestamps if self.frame == "absolute" else self.times
        placed = [value for value in x if value is not None]
        if len(placed) != length or placed != sorted(placed):
            raise ValueError("Assay coordinates must be present and sorted in their frame")
        if self.original_point_count < length or self.downsampled != (
            self.original_point_count > length
        ):
            raise ValueError("Assay point counts must agree with downsampled and times")
        return self
