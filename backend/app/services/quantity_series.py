"""Independent channel and assay series for the run editor."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.assay_rows import Censoring
from app.models.domain import CHANNEL_QUALITY_CODES
from app.schemas.auth import Principal
from app.schemas.catalogue_readiness import PilotMetricApproval
from app.schemas.series import AcquisitionRead
from app.services.channel_points import ChannelPoints
from app.services.channel_series import read_channel_series
from app.services.run_companions import RunAssayObservation, read_run_assay_observations

BIOMASS_SPECIES = ("biomass", "viable_cells")


@dataclass(slots=True)
class PlotReading:
    time_hours: float | None
    value: float | None
    quality: str
    censoring: Censoring | None = None


@dataclass(slots=True)
class _SuggestionSeries:
    acquisition: AcquisitionRead
    unit_id: UUID | None
    unit: str | None
    points: ChannelPoints | list[PlotReading]
    assay_method: str | None = None

    def suggestion_points(self, approval: PilotMetricApproval) -> list[PlotReading]:
        points = self.points
        if isinstance(points, list):
            return points
        approved = [approval.admits_source(s.source_unit_id) for s in points.sources]
        return [
            PlotReading(time, value if numeric else None, CHANNEL_QUALITY_CODES[quality])
            for time, value, numeric, quality, source in zip(
                points.time_hours.tolist(),
                points.value.tolist(),
                points.plottable.tolist(),
                points.quality.tolist(),
                points.source.tolist(),
                strict=True,
            )
            if approved[source]
        ]


def _assay_series(
    observations: Iterable[RunAssayObservation],
    approvals: dict[UUID, PilotMetricApproval],
) -> list[tuple[UUID, _SuggestionSeries]]:
    groups: dict[tuple[UUID, UUID, int | None, UUID | None, str | None], list[PlotReading]] = {}
    series: list[tuple[UUID, _SuggestionSeries]] = []
    for row in observations:
        approval = approvals.get(row.metric_id)
        if approval is None or not approval.admits_source(row.source_unit_id):
            continue
        key = (row.metric_id, row.acquisition.id, row.metric_version, row.unit_id, row.method)
        if key not in groups:
            points: list[PlotReading] = []
            groups[key] = points
            series.append(
                (
                    row.metric_id,
                    _SuggestionSeries(row.acquisition, row.unit_id, row.unit, points, row.method),
                )
            )
        groups[key].append(PlotReading(row.time_hours, row.value, row.quality, row.censoring))
    return series


def numeric_series(
    db: Session,
    actor: Principal,
    run_id: UUID,
    origin: datetime | None,
    approvals: dict[UUID, PilotMetricApproval],
) -> dict[UUID, list[_SuggestionSeries]]:
    numeric: dict[UUID, list[_SuggestionSeries]] = {}
    channels = read_channel_series(db, actor, run_ids=[run_id]).series
    gaps = {
        (item.identity.measurement_type_id, item.identity.acquisition.id)
        for item in channels
        if item.import_gap
    }
    for channel in channels:
        identity = channel.identity
        if identity.measurement_type_id is None:
            continue
        if (identity.measurement_type_id, identity.acquisition.id) in gaps:
            continue
        series = _SuggestionSeries(
            identity.acquisition, identity.unit_id, identity.unit, channel.points
        )
        numeric.setdefault(identity.measurement_type_id, []).append(series)
    for metric_id, series in _assay_series(
        read_run_assay_observations(db, run_id, origin=origin), approvals
    ):
        numeric.setdefault(metric_id, []).append(series)
    return numeric
