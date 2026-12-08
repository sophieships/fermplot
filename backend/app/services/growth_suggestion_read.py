"""A run's growth suggestion, read from its channel rows and never stored."""

from __future__ import annotations

from dataclasses import asdict
from functools import partial
from uuid import UUID

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.authorization import active_workspace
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
from app.services.channel_series import ChannelSeries, read_channel_series
from app.services.growth_suggestion import SuggestionPoint, suggest_growth
from app.services.scientific_methods import EVALUATOR_VERSION, RateScalarResult
from app.services.scientific_rate_units import log_chain_compatible

BIOMASS_QUANTITY_KIND = "concentration"
BIOMASS_SPECIES = ("biomass", "viable_cells")


def _series_points(series: ChannelSeries) -> list[SuggestionPoint]:
    points = series.points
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
    """Suggest a growth window and rate from the run's channel rows; nothing is stored.

    Without ``metric_id`` the series is the run's one biomass or viable-cell concentration
    metric that holds a number. The suggestion never joins two series. A series whose
    unit has an offset from its root unit, such as degrees Celsius against kelvin, has no
    log-linear rate and answers ``log_unit_incompatible``.

    Raises:
        NotVisible: the actor's workspace holds no such run.
        Refusal: 404 ``metric_not_found`` when ``metric_id`` names no metric that holds
            a number on the run.
    """
    revision = db.scalar(
        select(Run.data_revision).where(
            Run.workspace_id == active_workspace(actor).id, Run.id == run_id
        )
    )
    if revision is None:
        raise NotVisible()
    metrics = [
        SuggestionMetric(id=row.id, code=row.code, name=row.name)
        for row in db.execute(
            select(MeasurementType.id, MeasurementType.code, MeasurementType.name)
            .where(
                MeasurementType.id == metric_id
                if metric_id is not None
                else MeasurementType.is_active
                & (MeasurementType.quantity_kind == BIOMASS_QUANTITY_KIND)
                & MeasurementType.species.in_(BIOMASS_SPECIES)
            )
            .order_by(MeasurementType.name, MeasurementType.code)
        )
    ]
    numeric: dict[UUID, list[ChannelSeries]] = {}
    if metrics:
        read = read_channel_series(
            db, actor, run_ids=[run_id], metric_codes=[metric.code for metric in metrics]
        )
        for series in read.series:
            if series.points.plottable.any():
                numeric.setdefault(series.identity.measurement_type_id, []).append(series)
    present = [metric for metric in metrics if metric.id in numeric]

    result = partial(
        GrowthSuggestionRead,
        run_id=run_id,
        data_revision=str(revision),
        quality=qualities,
        evaluator_version=EVALUATOR_VERSION,
    )
    if not present:
        if metric_id is not None:
            raise Refusal(RefusalKind.NOT_FOUND, "metric_not_found", headers=NO_STORE)
        return result(outcome="no_biomass_metric")
    if len(present) > 1:
        return result(
            outcome="metric_choice_required",
            candidates=[SuggestionCandidate(metric=metric) for metric in present],
        )
    (metric,) = present
    codes = [CHANNEL_QUALITY_CODES.index(quality) for quality in qualities]
    holding = [
        series
        for series in numeric[metric.id]
        if (series.points.plottable & np.isin(series.points.quality, codes)).any()
    ]
    if len(holding) > 1:
        return result(
            outcome="series_choice_required",
            metric=metric,
            candidates=[
                SuggestionCandidate(
                    metric=metric,
                    acquisition=series.identity.acquisition,
                    unit=series.identity.unit,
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
        acquisition=series.identity.acquisition,
        unit=series.identity.unit,
    )
    unit_id = series.identity.unit_id
    if unit_id is not None and not log_chain_compatible(
        unit_id, {unit.id: unit for unit in db.scalars(select(Unit))}
    ):
        return of_series(outcome="log_unit_incompatible")
    suggestion = suggest_growth(_series_points(series), qualities)
    window, rate = suggestion.window, suggestion.rate
    chosen = partial(of_series, search_nonpositive_excluded=suggestion.search_nonpositive_excluded)
    if window.budget_exceeded:
        return chosen(outcome="search_budget_exceeded")
    if rate is None or window.start_hours is None or window.end_hours is None:
        return chosen(outcome="no_window")
    return chosen(
        outcome="suggested",
        window=SuggestionWindow(start_hours=window.start_hours, end_hours=window.end_hours),
        rate=_rate(rate, suggestion.doubling_time_hours),
        accounting=SuggestionAccounting(**asdict(rate.accounting)),
    )
