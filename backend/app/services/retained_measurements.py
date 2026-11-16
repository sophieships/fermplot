"""Bounded PostgreSQL selection for plot-ready measurement series."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence
from uuid import UUID

from sqlalchemy import (
    Integer,
    and_,
    case,
    cast,
    false,
    func,
    literal,
    or_,
    select,
)
from sqlalchemy.orm import Session

from app.core.authorization import active_workspace
from app.core.measurement_identity import metric_code_expression, metric_filter
from app.core.quality import missing_reading_sql
from app.models.domain import (
    Measurement,
    MeasurementNormalized,
    MeasurementType,
    ProcessPhase,
    Unit,
    ValueCondition,
)
from app.schemas.auth import Principal
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.scientific_eligibility import measurement_ineligibility_reason

GAP_FACTOR = 4
CADENCE_GAP = "cadence"
SOURCE_UNAVAILABLE_GAP = "source_unavailable"


SERIES_COLUMNS = (
    "run_id",
    "acquisition_id",
    "measurement_type_id",
    "measurement_type_version",
    "unit_id",
    "unit",
)


def _phase_predicate(phase_type: str):
    relative_match = or_(
        and_(
            ProcessPhase.start_time_hours.is_(None),
            ProcessPhase.end_time_hours.is_(None),
        ),
        and_(
            Measurement.time_hours.isnot(None),
            or_(
                ProcessPhase.start_time_hours.is_(None),
                Measurement.time_hours >= ProcessPhase.start_time_hours,
            ),
            or_(
                ProcessPhase.end_time_hours.is_(None),
                Measurement.time_hours <= ProcessPhase.end_time_hours,
            ),
        ),
    )
    absolute_match = or_(
        and_(
            ProcessPhase.start_ts_utc.is_(None),
            ProcessPhase.end_ts_utc.is_(None),
        ),
        and_(
            Measurement.ts_utc.isnot(None),
            or_(
                ProcessPhase.start_ts_utc.is_(None),
                Measurement.ts_utc >= ProcessPhase.start_ts_utc,
            ),
            or_(
                ProcessPhase.end_ts_utc.is_(None),
                Measurement.ts_utc <= ProcessPhase.end_ts_utc,
            ),
        ),
    )
    return (
        select(literal(1))
        .where(
            ProcessPhase.run_id == Measurement.run_id,
            ProcessPhase.phase_type == phase_type,
            relative_match,
            absolute_match,
        )
        .exists()
    )


def _domain_filters(
    db: Session,
    actor: Principal,
    *,
    run_ids: Sequence[str | UUID],
    metric_codes: Sequence[str] | None,
    start_hours: float | None,
    end_hours: float | None,
    phase_type: str | None,
    acquisition_ids: Sequence[UUID] | None = None,
):
    filters = [
        Measurement.run_id.in_(run_ids),
        Measurement.workspace_id == active_workspace(actor).id,
    ]
    if acquisition_ids is not None:
        filters.append(Measurement.acquisition_id.in_(acquisition_ids))
    if metric_codes is not None:
        bindable_codes = [code for code in metric_codes if "\x00" not in code]
        if bindable_codes:
            type_ids = {
                row.id
                for row in db.execute(
                    select(MeasurementType.id).where(MeasurementType.code.in_(bindable_codes))
                )
            }
            filters.append(metric_filter(bindable_codes, type_ids))
        else:
            filters.append(false())
    if start_hours is not None:
        filters.append(Measurement.time_hours >= start_hours)
    if end_hours is not None:
        filters.append(Measurement.time_hours <= end_hours)
    if phase_type is not None:
        filters.append(_phase_predicate(phase_type))
    return filters


def display_name_expression(variable_name):
    """Public display name per `measurement_metric_identity`; `nullif` mirrors `"" or next`."""
    return func.coalesce(
        func.nullif(Measurement.measurement_metadata["variable_display_name"].astext, ""),
        func.nullif(MeasurementType.name, ""),
        variable_name,
    )


def _unit_expression():
    """Unit symbol, read from measurement metadata exactly as the ORM path does."""
    return func.coalesce(Unit.symbol, Measurement.measurement_metadata["unit_symbol"].astext)


def _series_columns(relation):
    return tuple(relation.c[name] for name in SERIES_COLUMNS)


def _origin_columns():
    origin = Measurement.observation_origin
    return (
        func.coalesce(origin["data_source_id"].astext, origin["entry_id"].astext, "").label(
            "origin_source"
        ),
        case(
            (
                and_(
                    Measurement.acquisition_id.isnot(None), origin["kind"].astext == "source_cell"
                ),
                cast(origin["row_index"].astext, Integer),
            ),
            else_=0,
        ).label("origin_row"),
        func.coalesce(origin["column_name"].astext, origin["sample_id"].astext, "").label(
            "origin_column"
        ),
        func.coalesce(origin["measurement_type_id"].astext, "").label("origin_metric"),
    )


def _unavailable_expression():
    return Measurement.value_condition != ValueCondition.FINITE.value


def measurement_series_statement(filters, *, unit_fingerprints: dict[str, str]):
    """Keep native partition and origin-order columns in the shared filtered relation."""
    variable_name = metric_code_expression()
    return (
        select(
            Measurement.id.label("measurement_id"),
            Measurement.run_id.label("run_id"),
            Measurement.acquisition_id,
            Measurement.measurement_type_id,
            Measurement.measurement_type_version,
            Measurement.unit_id,
            variable_name.label("variable_name"),
            _unit_expression().label("unit"),
            MeasurementType.method.label("method"),
            MeasurementType.basis.label("basis"),
            MeasurementType.code.isnot(None).label("has_metric_code"),
            Measurement.time_hours.label("time_hours"),
            Measurement.ts_utc,
            Measurement.value_numeric.label("value_numeric"),
            _unavailable_expression().label("unavailable"),
            Measurement.quality,
            case(
                (Measurement.acquisition_id.is_(None), literal("acquisition_unresolved")),
                (MeasurementType.id.is_(None), literal("metric_identity_unresolved")),
                else_=measurement_ineligibility_reason(
                    Measurement, MeasurementNormalized, unit_fingerprints=unit_fingerprints
                ),
            ).label("ineligibility_reason"),
            *_origin_columns(),
        )
        .select_from(Measurement)
        .outerjoin(MeasurementType, Measurement.measurement_type_id == MeasurementType.id)
        .outerjoin(Unit, Measurement.unit_id == Unit.id)
        .outerjoin(
            MeasurementNormalized, Measurement.normalized_measurement_id == MeasurementNormalized.id
        )
        .where(*filters)
    )


@dataclass(frozen=True)
class DiscoveredSeriesCounts:
    """Native partitions and capped point bounds taken without transferring observations."""

    discovered_series: int
    eligible_observations: int
    observation_ceiling: int
    series_ceiling: int
    retained_point_bound: int | None

    @property
    def observations_over_ceiling(self) -> bool:
        """Report whether the capped count reached its ceiling instead of a total."""
        return self.eligible_observations > self.observation_ceiling

    @property
    def series_over_ceiling(self) -> bool:
        """Report whether more native series exist than the selection may return."""
        return self.discovered_series > self.series_ceiling


def count_discovered_series(
    db: Session,
    actor: Principal,
    *,
    run_ids: Sequence[str | UUID],
    observation_ceiling: int,
    series_ceiling: int,
    point_budget: int,
    metric_codes: Sequence[str] | None = None,
    acquisition_ids: Sequence[UUID] | None = None,
    start_hours: float | None = None,
    end_hours: float | None = None,
    phase_type: str | None = None,
) -> DiscoveredSeriesCounts:
    """Count the discovered native series and bound the points they could retain.

    Both counts stop one step past their ceiling, so a refusal never pays to enumerate
    an unbounded selection: the grouped partitions are limited to one more than the
    series ceiling, and the eligible observations to one more than theirs. Quality is
    deliberately not applied, because a series the caller filtered out still occupies the
    selection's series budget. ``retained_point_bound`` sums each series' own plottable
    count capped at the point budget, which is the exact ceiling extraction can reach; it
    is ``None`` once the series ceiling itself is exceeded, where the partial sum over the
    limited groups would mean nothing.
    """
    if observation_ceiling < 1 or series_ceiling < 1 or point_budget < 1:
        raise ValueError("Discovery ceilings and the point budget must be positive")
    unit_fingerprints = unit_evidence_fingerprints(db)
    domain = measurement_series_statement(
        _domain_filters(
            db,
            actor,
            run_ids=run_ids,
            metric_codes=metric_codes,
            start_hours=start_hours,
            end_hours=end_hours,
            phase_type=phase_type,
            acquisition_ids=acquisition_ids,
        ),
        unit_fingerprints=unit_fingerprints,
    ).subquery("discovery_domain")
    plottable = and_(
        domain.c.ineligibility_reason.is_(None),
        domain.c.variable_name.isnot(None),
        domain.c.time_hours.isnot(None),
        ~missing_reading_sql(domain.c.value_numeric),
    )
    partitions = (
        select(
            *_series_columns(domain),
            func.count().filter(plottable).label("plottable_count"),
        )
        .where(domain.c.acquisition_id.isnot(None), domain.c.measurement_type_id.isnot(None))
        .group_by(*_series_columns(domain))
        .limit(series_ceiling + 1)
        .subquery("discovered_series")
    )
    discovered, retained_bound = db.execute(
        select(
            func.count(),
            func.coalesce(
                func.sum(func.least(partitions.c.plottable_count, point_budget)), 0
            ),
        ).select_from(partitions)
    ).one()
    capped = (
        select(literal(1))
        .select_from(domain)
        .where(plottable)
        .limit(observation_ceiling + 1)
        .subquery("capped_eligible_observations")
    )
    return DiscoveredSeriesCounts(
        discovered_series=discovered,
        eligible_observations=db.execute(
            select(func.count()).select_from(capped)
        ).scalar_one(),
        observation_ceiling=observation_ceiling,
        series_ceiling=series_ceiling,
        retained_point_bound=None if discovered > series_ceiling else int(retained_bound),
    )
