"""A run's growth suggestion from channel and assay observations."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import datetime
from functools import partial
from math import isfinite
from uuid import UUID

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import active_workspace
from app.core.quality import SelectableQuality
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.kernel.wire import NO_STORE
from app.models.domain import CHANNEL_QUALITY_CODES, MeasurementType, Run, Unit
from app.schemas.auth import Principal
from app.schemas.growth_suggestion import (
    GrowthSuggestionRead,
    SuggestionAccounting,
    SuggestionCandidate,
    SuggestionMetric,
    SuggestionRate,
    SuggestionWindow,
)
from app.schemas.series import AcquisitionRead
from app.services.channel_points import ChannelPoints
from app.services.channel_series import read_channel_series
from app.services.growth_suggestion import SuggestionPoint, suggest_growth
from app.services.run_companions import RunAssayObservation, read_run_assay_observations
from app.services.scientific_methods import EVALUATOR_VERSION, RateScalarResult
from app.services.scientific_rate_units import log_chain_compatible

BIOMASS_SPECIES = ("biomass", "viable_cells")


@dataclass(slots=True)
class _SuggestionSeries:
    acquisition: AcquisitionRead
    unit_id: UUID | None
    unit: str | None
    points: ChannelPoints | list[SuggestionPoint]
    import_gap: bool = False

    def holds_numbers(self, qualities: tuple[SelectableQuality, ...] | None = None) -> bool:
        if isinstance(self.points, ChannelPoints):
            numeric = self.points.plottable
            if qualities is not None:
                codes = [CHANNEL_QUALITY_CODES.index(quality) for quality in qualities]
                numeric &= np.isin(self.points.quality, codes)
            return bool(numeric.any())
        return any(
            point.time_hours is not None
            and point.value is not None
            and isfinite(point.value)
            and (qualities is None or point.quality in qualities)
            for point in self.points
        )

    def suggestion_points(self) -> list[SuggestionPoint]:
        points = self.points
        if isinstance(points, list):
            return points
        return [
            SuggestionPoint(time, value if numeric else None, CHANNEL_QUALITY_CODES[quality])
            for time, value, numeric, quality in zip(
                points.time_hours.tolist(),
                points.value.tolist(),
                points.plottable.tolist(),
                points.quality.tolist(),
                strict=True,
            )
        ]


def _assay_series(
    observations: Iterable[RunAssayObservation],
) -> list[tuple[UUID, _SuggestionSeries]]:
    groups: dict[tuple[UUID, UUID, int | None, UUID | None, str | None], list[SuggestionPoint]] = {}
    series: list[tuple[UUID, _SuggestionSeries]] = []
    for row in observations:
        key = (row.metric_id, row.acquisition.id, row.metric_version, row.unit_id, row.method)
        if key not in groups:
            points: list[SuggestionPoint] = []
            groups[key] = points
            series.append(
                (row.metric_id, _SuggestionSeries(row.acquisition, row.unit_id, row.unit, points))
            )
        groups[key].append(SuggestionPoint(row.time_hours, row.value, row.quality))
    return series


def _numeric_series(
    db: Session, actor: Principal, run_id: UUID, origin: datetime | None
) -> dict[UUID, list[_SuggestionSeries]]:
    numeric: dict[UUID, list[_SuggestionSeries]] = {}
    for channel in read_channel_series(db, actor, run_ids=[run_id]).series:
        identity = channel.identity
        series = _SuggestionSeries(
            identity.acquisition,
            identity.unit_id,
            identity.unit,
            channel.points,
            channel.import_gap,
        )
        if identity.measurement_type_id is not None and series.holds_numbers():
            numeric.setdefault(identity.measurement_type_id, []).append(series)

    channel_metrics = set(numeric)
    assays = read_run_assay_observations(db, run_id, origin=origin)
    for metric_id, series in _assay_series(
        row for row in assays if row.metric_id not in channel_metrics
    ):
        if series.holds_numbers():
            numeric.setdefault(metric_id, []).append(series)
    return numeric


def _rate(rate: RateScalarResult, doubling_time_hours: float | None) -> SuggestionRate:
    return SuggestionRate(
        value=rate.value,
        doubling_time_hours=doubling_time_hours,
        r_squared=rate.fit.r_squared,
        n=rate.fit.n,
        standard_error=rate.fit.standard_error,
        outcome=rate.outcome.value,
        reason=rate.reason.value if rate.reason is not None else None,
    )


def read_growth_suggestion(
    db: Session,
    actor: Principal,
    run_id: UUID,
    *,
    metric_id: UUID | None = None,
    qualities: tuple[SelectableQuality, ...] = ("good",),
) -> GrowthSuggestionRead:
    """Suggest a growth window and rate from one series on the run.

    Without ``metric_id`` the candidate measures biomass or viable-cell concentration
    or optical density. Numeric channel series take precedence within a metric. A
    series whose unit has an offset from its root unit has no log-linear rate.

    Raises:
        NotVisible: the actor's workspace holds no such run.
        Refusal: 404 ``metric_not_found`` when ``metric_id`` names no metric that holds
            a usable number on the run.
    """
    workspace_id = active_workspace(actor).id
    run = db.execute(
        select(Run.data_revision, Run.origin_ts_utc).where(
            Run.workspace_id == workspace_id, Run.id == run_id
        )
    ).one_or_none()
    if run is None:
        raise NotVisible()
    numeric = _numeric_series(db, actor, run_id, run.origin_ts_utc)
    run_metrics = db.scalars(
        select(MeasurementType)
        .where(MeasurementType.id.in_(numeric))
        .order_by(MeasurementType.name, MeasurementType.code)
    ).all()
    available_metrics = [
        SuggestionMetric(id=metric.id, code=metric.code, name=metric.name) for metric in run_metrics
    ]
    present = [
        read
        for metric, read in zip(run_metrics, available_metrics, strict=True)
        if (
            metric.id == metric_id
            if metric_id is not None
            else metric.is_active
            and (
                metric.quantity_kind == "optical_density"
                or (metric.quantity_kind == "concentration" and metric.species in BIOMASS_SPECIES)
            )
        )
    ]
    result = partial(
        GrowthSuggestionRead,
        run_id=run_id,
        data_revision=str(run.data_revision),
        quality=qualities,
        evaluator_version=EVALUATOR_VERSION,
        available_metrics=available_metrics,
    )
    if not present:
        if metric_id is not None:
            raise Refusal(RefusalKind.NOT_FOUND, "metric_not_found", headers=NO_STORE)
        return result(
            outcome="no_biomass_metric",
            message="No biomass, viable-cell or optical-density data on this run",
        )
    if len(present) > 1:
        return result(
            outcome="metric_choice_required",
            candidates=[SuggestionCandidate(metric=metric) for metric in present],
        )
    (metric,) = present
    holding = [item for item in numeric[metric.id] if item.holds_numbers(qualities)]
    if len(holding) > 1:
        return result(
            outcome="series_choice_required",
            metric=metric,
            candidates=[
                SuggestionCandidate(
                    metric=metric,
                    acquisition=series.acquisition,
                    unit=series.unit,
                )
                for series in holding
            ],
        )
    if not holding:
        return result(outcome="no_window", metric=metric)
    (series,) = holding
    of_series = partial(
        result,
        metric=metric,
        acquisition=series.acquisition,
        unit=series.unit,
    )
    if series.import_gap:
        return of_series(outcome="no_window", message="Readings were left out during import.")
    unit_id = series.unit_id
    if unit_id is not None and not log_chain_compatible(
        unit_id, {unit.id: unit for unit in db.scalars(select(Unit))}
    ):
        return of_series(outcome="log_unit_incompatible")
    suggestion = suggest_growth(series.suggestion_points(), qualities)
    window, rate = suggestion.window, suggestion.rate
    chosen = partial(of_series, search_nonpositive_excluded=suggestion.search_nonpositive_excluded)
    if window.budget_exceeded:
        return chosen(outcome="search_budget_exceeded")
    if rate is None or window.start_hours is None or window.end_hours is None:
        return chosen(outcome="no_window")
    return chosen(
        outcome="suggested",
        window=SuggestionWindow(
            start_hours=window.start_hours,
            end_hours=window.end_hours,
            starts_at_first_reading=suggestion.starts_at_first_reading,
        ),
        rate=_rate(rate, suggestion.doubling_time_hours),
        accounting=SuggestionAccounting(**asdict(rate.accounting)),
    )
