"""Bounded PostgreSQL selection for plot-ready measurement series."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence
from uuid import UUID

import numpy as np
from sqlalchemy import (
    Float,
    Integer,
    and_,
    case,
    cast,
    func,
    literal,
    null,
    select,
)
from sqlalchemy.orm import Session, load_only

from app.core.authorization import active_workspace
from app.core.measurement_identity import metric_code_expression
from app.models.domain import (
    CurationAction,
    Measurement,
    MeasurementChannel,
    MeasurementNormalized,
    MeasurementPointOverride,
    MeasurementType,
    Unit,
    ValueCondition,
)
from app.schemas.auth import Principal
from app.services.channel_fetch import fetch_stored_channels
from app.services.channel_series import point_reasons
from app.services.channel_windows import in_phase, phase_windows, within
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.scientific_eligibility import measurement_ineligibility_reason
from app.services.stored_channel_eligibility import stored_channel_ineligibility

GAP_FACTOR = 4
CADENCE_GAP = "cadence"
SOURCE_UNAVAILABLE_GAP = "source_unavailable"


def display_name_expression(variable_name):
    """Public display name: metadata display name, metric name, then code; empty is absent."""
    return func.coalesce(
        func.nullif(Measurement.measurement_metadata["variable_display_name"].astext, ""),
        func.nullif(MeasurementType.name, ""),
        variable_name,
    )


def _unit_expression():
    """Unit symbol, read from measurement metadata exactly as the ORM path does."""
    return func.coalesce(Unit.symbol, Measurement.measurement_metadata["unit_symbol"].astext)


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
    """Native series and capped point bounds, counted on channel rows."""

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


_DISCOVERY_CONSTANTS = (
    MeasurementChannel.id,
    MeasurementChannel.run_id,
    MeasurementChannel.acquisition_id,
    MeasurementChannel.measurement_type_id,
    MeasurementChannel.measurement_type_version,
    MeasurementChannel.unit_id,
    MeasurementChannel.source_unit_id,
    MeasurementChannel.unit_resolution,
    MeasurementChannel.unit_evidence,
    MeasurementChannel.unit_review,
    MeasurementChannel.first_time_hours,
    MeasurementChannel.last_time_hours,
)


def _numbered_count():
    missing = (
        func.coalesce(func.cardinality(func.array_positions(MeasurementChannel.value, element)), 0)
        for element in (cast(literal("NaN"), Float), cast(null(), Float))
    )
    return MeasurementChannel.point_count - sum(missing)


def _discovery_channels(
    db: Session,
    workspace_id: UUID,
    *,
    run_ids: Sequence[str | UUID],
    metric_codes: Sequence[str] | None,
    acquisition_ids: Sequence[UUID] | None,
    start_hours: float | None,
    end_hours: float | None,
):
    """Read the constants of every channel row the selection can hold, without its points.

    Each row comes with its metric code, its unit, its count of points that hold a number
    and whether an applied override sets a value on its column.
    """
    value_overridden = (
        select(literal(1))
        .select_from(MeasurementPointOverride)
        .join(CurationAction, CurationAction.id == MeasurementPointOverride.curation_action_id)
        .where(
            MeasurementPointOverride.workspace_id == MeasurementChannel.workspace_id,
            MeasurementPointOverride.data_source_id == MeasurementChannel.data_source_id,
            MeasurementPointOverride.column_name == MeasurementChannel.column_name,
            MeasurementPointOverride.value.is_not(None),
            CurationAction.status == "applied",
        )
        .exists()
    )
    filters = [
        MeasurementChannel.run_id.in_(run_ids),
        MeasurementChannel.workspace_id == workspace_id,
    ]
    if acquisition_ids is not None:
        filters.append(MeasurementChannel.acquisition_id.in_(acquisition_ids))
    if metric_codes is not None:
        filters.append(
            MeasurementType.code.in_([code for code in metric_codes if "\x00" not in code])
        )
    if start_hours is not None:
        filters.append(MeasurementChannel.last_time_hours >= start_hours)
    if end_hours is not None:
        filters.append(MeasurementChannel.first_time_hours <= end_hours)
    return db.execute(
        select(
            MeasurementChannel,
            MeasurementType.code,
            func.coalesce(Unit.symbol, MeasurementChannel.unit_symbol),
            _numbered_count(),
            value_overridden,
        )
        .join(MeasurementType, MeasurementType.id == MeasurementChannel.measurement_type_id)
        .outerjoin(Unit, Unit.id == MeasurementChannel.unit_id)
        .where(*filters)
        .options(load_only(*_DISCOVERY_CONSTANTS, raiseload=True))
    ).all()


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

    A series and its eligible observations are those ``read_channel_series`` gives the
    same selection with every quality kept: a point counts when it is inside the window
    and the phase, its unit is eligible and it holds a number once overrides apply.
    Quality is deliberately not applied, because a series the caller filtered out still
    occupies the selection's series budget.

    A channel row that the window, the phase, a point's unit review or a value override
    does not divide is counted in SQL from its constants and its value array's missing
    count. Only the other rows are fetched with their points, and not even those once
    both counts are already past their ceilings. Each count stops one step past its
    ceiling. ``retained_point_bound`` sums each series' own count capped at the point
    budget, the exact ceiling extraction can reach; it is ``None`` once the series ceiling
    is exceeded.
    """
    if observation_ceiling < 1 or series_ceiling < 1 or point_budget < 1:
        raise ValueError("Discovery ceilings and the point budget must be positive")
    workspace_id = active_workspace(actor).id
    unit_fingerprints = unit_evidence_fingerprints(db)
    counts: dict[tuple, int] = {}
    divided: dict[UUID, tuple[tuple, str]] = {}
    for channel, code, unit, numbered, value_overridden in _discovery_channels(
        db,
        workspace_id,
        run_ids=run_ids,
        metric_codes=metric_codes,
        acquisition_ids=acquisition_ids,
        start_hours=start_hours,
        end_hours=end_hours,
    ):
        key = (
            channel.run_id,
            channel.acquisition_id,
            channel.measurement_type_id,
            channel.measurement_type_version,
            channel.unit_id,
            unit,
        )
        ineligibility = stored_channel_ineligibility(channel, unit_fingerprints=unit_fingerprints)
        whole = (
            phase_type is None
            and (start_hours is None or channel.first_time_hours >= start_hours)
            and (end_hours is None or channel.last_time_hours <= end_hours)
        )
        if whole and not value_overridden and not ineligibility.reviewed:
            counts[key] = counts.get(key, 0) + (0 if ineligibility.reason else numbered)
        else:
            divided[channel.id] = (key, code)

    settled = len(counts) > series_ceiling and sum(counts.values()) > observation_ceiling
    if divided and not settled:
        run_scope = sorted({key[0] for key, _ in divided.values()})
        windows = None if phase_type is None else phase_windows(db, run_scope, phase_type)
        for stored in fetch_stored_channels(
            db,
            workspace_id,
            run_ids=run_scope,
            metric_codes=sorted({code for _, code in divided.values()}),
            acquisition_ids=sorted({key[1] for key, _ in divided.values()}),
            start_hours=start_hours,
            end_hours=end_hours,
        ):
            if stored.channel.id not in divided:
                continue
            inside = within(stored.time_hours, start_hours, end_hours)
            if windows is not None:
                inside &= in_phase(stored, windows.get(stored.channel.run_id, []))
            if not inside.any():
                continue
            admitted = point_reasons(stored, unit_fingerprints) == None  # noqa: E711 - elementwise
            key = divided[stored.channel.id][0]
            counts[key] = counts.get(key, 0) + int(
                (inside & admitted & ~np.isnan(stored.value)).sum()
            )

    discovered = min(len(counts), series_ceiling + 1)
    return DiscoveredSeriesCounts(
        discovered_series=discovered,
        eligible_observations=min(sum(counts.values()), observation_ceiling + 1),
        observation_ceiling=observation_ceiling,
        series_ceiling=series_ceiling,
        retained_point_bound=None
        if discovered > series_ceiling
        else sum(min(count, point_budget) for count in counts.values()),
    )
