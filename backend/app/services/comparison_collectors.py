"""Send full-resolution comparison readings to the requested consumers."""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session

from app.core.quality import MeasurementQuality
from app.schemas.series import SeriesView
from app.services.channel_series import ChannelSeriesRead
from app.services.comparison_at_time import ComparisonAtTimes
from app.services.comparison_treatments import ComparisonTreatments

# Part of every comparison fingerprint: raise it when unchanged inputs can give a different
# comparison result, so links saved under the earlier calculation ask for a refresh.
COMPARISON_CALCULATION_VERSION = 1


@dataclass(frozen=True)
class ComparisonCollectors:
    """Feed nearest-time cells and treatment channels from one native channel read."""

    at_times: ComparisonAtTimes | None
    treatments: ComparisonTreatments | None

    @property
    def metric_codes(self) -> set[str]:
        """Return additional metrics requested for nearest-time cells."""
        return self.at_times.metric_codes if self.at_times else set()

    def read_channels(
        self,
        result: ChannelSeriesRead,
        anchors: dict[str, datetime],
        *,
        anchored: bool,
        absolute: bool,
    ) -> None:
        """Distribute channel observations to each requested collector."""
        if self.at_times is not None:
            self.at_times.read_channels(result, anchors, anchored=anchored, absolute=absolute)
        if self.treatments is not None:
            self.treatments.read_channels(result, anchors, anchored=anchored)

    def read_assays(
        self,
        db: Session,
        views: dict[str, SeriesView],
        qualities: tuple[MeasurementQuality, ...],
        phase_filter: str | None,
    ) -> None:
        """Collect nearest-time assays, including metrics outside the plotted selection."""
        if self.at_times is not None:
            self.at_times.read_assays(db, views, qualities, phase_filter)
