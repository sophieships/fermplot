"""Series available for a reviewed run declaration."""

from math import isfinite
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import active_workspace
from app.core.analysis_event_choices import event_value_tolerance_by_source
from app.core.assay_rows import Censoring
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import MeasurementType, Unit
from app.schemas.auth import Principal
from app.schemas.response_templates import HARVEST_TITER
from app.schemas.run_quantities import QuantityInputs, QuantityPlotData, QuantitySeries
from app.schemas.scientific_specs import IntervalWindow
from app.services.channel_decimation import decimate_series
from app.services.channel_points import ChannelPoints
from app.services.growth_window import growth_window
from app.services.import_windows import ImportWindows
from app.services.pilot_plan_selection import active_plan, current_plan
from app.services.quantity_series import BIOMASS_SPECIES, numeric_series
from app.services.run_commands import visible_run
from app.services.run_opening_amounts import run_opening_context
from app.services.scientific_catalog import harvest_titer_metric, read_catalog_epoch


def quantity_plot(
    points: list[tuple[float, float]], limits: list[tuple[float, float, Censoring]]
) -> QuantityPlotData:
    points.sort()
    limits.sort()

    def reduced[T: tuple[float, float] | tuple[float, float, Censoring]](rows: list[T]) -> list[T]:
        if len(rows) <= 400:
            return rows
        kept = decimate_series([r[0] for r in rows], [r[1] for r in rows], 400).indices
        return [rows[int(i)] for i in kept]

    return QuantityPlotData(
        points=reduced(points), limits=reduced(limits), reading_count=len(points) + len(limits)
    )


def quantity_inputs(
    db: Session, actor: Principal, run_id: UUID, include_suspect: bool
) -> QuantityInputs:
    """Propose windows over the full series and send only plot points to the editor."""
    run = visible_run(db, active_workspace(actor).id, run_id)
    active = active_plan(db)
    if active is None:
        raise Refusal(
            RefusalKind.CONFLICT,
            "pilot_plan_missing",
            message="Ask an administrator to activate a reviewed catalog plan.",
        )
    plan = current_plan(db, active.registration, read_catalog_epoch(db))
    approvals = {m.metric_id: m for m in plan.metrics}
    available = numeric_series(db, actor, run_id, run.origin_ts_utc, approvals)
    metrics = db.execute(
        select(MeasurementType, harvest_titer_metric())
        .where(MeasurementType.id.in_(available), MeasurementType.is_active)
        .order_by(MeasurementType.name)
    )
    qualities = {"good", "suspect"} if include_suspect else {"good"}
    series = []
    gaps = ImportWindows(db, run.workspace_id)
    for metric, harvest_titer in metrics:
        approval = approvals.get(metric.id)
        if approval is None:
            continue
        for item in available[metric.id]:
            if item.unit_id is None or item.unit_id != approval.canonical_unit_id:
                continue
            if (
                sum(
                    other.acquisition.id == item.acquisition.id
                    and (item.assay_method is None or other.assay_method == item.assay_method)
                    for other in available[metric.id]
                )
                > 1
            ):
                continue
            points, limits = [], []
            for point in item.suggestion_points(approval):
                time, value = point.time_hours, point.value
                if (
                    point.quality not in qualities
                    or time is None
                    or value is None
                    or not isfinite(value)
                ):
                    continue
                if point.censoring:
                    limits.append((time, value, point.censoring))
                else:
                    points.append((time, value))
            if not points and not limits:
                continue
            plot = quantity_plot(points, limits)
            times = [t for t, _ in points]
            values = [v for _, v in points]
            suggested = None
            clock_gap = False
            window = None
            rates = [
                r
                for r in approval.rate_approvals or ()
                if r.fit == "log_linear" and r.input_basis.unit_id == item.unit_id
            ]
            if metric.quantity_kind == "optical_density" or (
                metric.quantity_kind == "concentration" and metric.species in BIOMASS_SPECIES
            ):
                window = growth_window(times, values)
                if window.start_hours is not None and window.end_hours is not None:
                    clock_gap = (
                        item.import_gap
                        and isinstance(item.points, ChannelPoints)
                        and any(
                            gaps.overlaps(
                                run_id,
                                source.ingestion_job_id,
                                source.column_name,
                                metric.code,
                                window.start_hours,
                                window.end_hours,
                            )
                            for source in item.points.sources
                        )
                    )
                    suggested = (
                        None
                        if clock_gap
                        else IntervalWindow(
                            kind="interval",
                            start_hours=window.start_hours,
                            end_hours=window.end_hours,
                        )
                    )
            series.append(
                QuantitySeries(
                    metric_id=metric.id,
                    name=metric.name,
                    species=metric.species,
                    quantity_kind=metric.quantity_kind,
                    acquisition=item.acquisition,
                    unit_id=item.unit_id,
                    unit=item.unit,
                    assay_method=item.assay_method,
                    log_rate=rates[0] if len(rates) == 1 else None,
                    suggested=suggested,
                    clock_gap=clock_gap,
                    nonpositive_excluded=window.nonpositive_excluded if window is not None else 0,
                    budget_exceeded=window is not None and window.budget_exceeded,
                    starts_at_first_reading=window is not None and window.starts_at_first_reading,
                    od_valid_max=(
                        float(metric.valid_range_max)
                        if metric.quantity_kind == "optical_density"
                        and metric.default_unit_id == item.unit_id
                        and metric.valid_range_max is not None
                        and max(values, default=0) > metric.valid_range_max
                        else None
                    ),
                    points=plot.points,
                    limits=plot.limits,
                    reading_count=plot.reading_count,
                    harvest_titer=harvest_titer,
                    event_tolerance_hours=event_value_tolerance_by_source(
                        "assay_results"
                        if item.acquisition.source_kind == "assay"
                        else "measurements",
                        metric.code,
                    ),
                )
            )
    return QuantityInputs(
        inoculation_hours=run_opening_context(db, run.id).inoculation_hours,
        calculation_units={
            unit.symbol: unit.id
            for unit in db.scalars(
                select(Unit).where(
                    Unit.symbol.in_(
                        [
                            "1",
                            "%",
                            "g/L",
                            "h",
                            "g·h/L",
                            "mM·h",
                            "cells·day/L",
                            "10^6 cell day/mL",
                            "1/h",
                            "g/L/h",
                            "L/h",
                            "kg/h",
                            "AU/h",
                            "10^6 cells/mL/h",
                            "cells/L/h",
                            "g/h",
                            "mM/h",
                        ]
                    )
                )
            )
        },
        harvest_titer=HARVEST_TITER,
        data_revision=str(run.data_revision),
        series=series,
    )
