"""Series available for a reviewed run declaration."""

from math import isfinite
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import active_workspace
from app.core.analysis_event_choices import event_value_tolerance_by_source
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import MeasurementType, Unit
from app.schemas.auth import Principal
from app.schemas.response_templates import HARVEST_TITER
from app.schemas.run_quantities import QuantityInputs, QuantitySeries
from app.schemas.scientific_specs import IntervalWindow
from app.services.channel_decimation import decimate_series
from app.services.growth_suggestion_read import BIOMASS_SPECIES, numeric_series
from app.services.growth_window import growth_window
from app.services.pilot_catalogue_plans import registered_plan, require_current_plan_catalogue
from app.services.pilot_plan_selection import active_plan
from app.services.run_commands import visible_run
from app.services.scientific_catalog import read_catalog_epoch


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
    require_current_plan_catalogue(db, active.registration, read_catalog_epoch(db))
    approvals = {m.metric_id: m for m in registered_plan(active.registration).metrics}
    available = numeric_series(db, actor, run_id, run.origin_ts_utc, prefer_channels=False)
    metrics = db.scalars(
        select(MeasurementType)
        .where(MeasurementType.id.in_(available), MeasurementType.is_active)
        .order_by(MeasurementType.name)
    )
    qualities = {"good", "suspect"} if include_suspect else {"good"}
    series = []
    for metric in metrics:
        approval = approvals.get(metric.id)
        if approval is None:
            continue
        for item in available[metric.id]:
            if item.unit_id is None or item.unit_id != approval.canonical_unit_id:
                continue
            if (
                sum(
                    other.acquisition.id == item.acquisition.id
                    and other.assay_method == item.assay_method
                    for other in available[metric.id]
                )
                > 1
            ):
                continue
            points = sorted(
                (p.time_hours, p.value)
                for p in item.suggestion_points()
                if p.quality in qualities
                and p.value is not None
                and isfinite(p.value)
                and p.time_hours is not None
            )
            if not points:
                continue
            times = [t for t, _ in points]
            values = [v for _, v in points]
            suggested = None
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
                    suggested = IntervalWindow(
                        kind="interval", start_hours=window.start_hours, end_hours=window.end_hours
                    )
            kept = decimate_series(times, values, 400).indices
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
                    points=[points[int(i)] for i in kept],
                    reading_count=len(points),
                    event_tolerance_hours=event_value_tolerance_by_source(
                        "assay_results"
                        if item.acquisition.source_kind == "assay"
                        else "measurements",
                        metric.code,
                    ),
                )
            )
    return QuantityInputs(
        calculation_units={
            unit.symbol: unit.id
            for unit in db.scalars(
                select(Unit).where(
                    Unit.symbol.in_(
                        [
                            "1",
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
