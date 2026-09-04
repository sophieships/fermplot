"""Persist one run origin and keep every timestamp-shaped measurement in its frame."""

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable, Literal, Protocol

from sqlalchemy import and_, case, func, literal, or_, select, text, update
from sqlalchemy.dialects.postgresql import TIMESTAMP
from sqlalchemy.orm import Session

from app.models.domain import (
    DataSource,
    DataSourceOriginProvenance,
    Measurement,
    MeasurementNormalized,
    MeasurementRaw,
    ProcessPhase,
    Run,
    RunOriginKind,
    Sample,
)

logger = logging.getLogger(__name__)

# The instant is derived from the run's declared origin, not read from the file,
# and a reader that plots wall clock needs to be able to tell the two apart.
PROJECTED_TIME_SOURCE = "projected"


class MeasurementTimeLike(Protocol):
    """Measurement fields required for temporal boundary derivation."""

    ts_utc: datetime | None
    time_hours: float | None


@dataclass(frozen=True)
class TemporalBoundaryResult:
    """Derived absolute run boundaries and whether timestamp data supplied the end."""

    start_ts_utc: datetime | None
    end_ts_utc: datetime | None
    source: Literal["absolute"] | None = None

    def __post_init__(self) -> None:
        """Validate co-nullity of start and end timestamps."""
        if (self.start_ts_utc is None) != (self.end_ts_utc is None):
            raise ValueError("start and end must both be set or both be None")


@dataclass(frozen=True)
class RunOriginResult:
    """Outcome of moving one run onto an origin: the origin, and what it cost in rows."""

    origin_ts_utc: datetime
    changed: bool
    rows_rebased: int


@dataclass(frozen=True)
class RunTimeFramePublication:
    """What publishing one successful generation did to the run's persisted time frame."""

    origin_ts_utc: datetime | None
    origin_changed: bool
    rows_rebased: int
    rows_projected: int


@dataclass(frozen=True)
class _TimestampOnly:
    """Minimal measurement shape for boundary derivation after an aggregate read."""

    ts_utc: datetime
    time_hours: float | None = None


def _as_utc(value: datetime | None) -> datetime | None:
    """Normalize datetimes to timezone-aware UTC values."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def derive_run_temporal_boundaries(
    measurements: Iterable[MeasurementTimeLike],
    origin_ts_utc: datetime | None,
    *,
    run_id: str | None = None,
    log: logging.Logger | None = None,
) -> TemporalBoundaryResult:
    """Return absolute boundaries only when the run has a physical origin."""
    active_logger = log or logger
    origin = _as_utc(origin_ts_utc)
    if origin is None:
        active_logger.warning(
            "Run %s has no absolute origin; leaving temporal boundaries NULL",
            run_id or "<unknown>",
        )
        return TemporalBoundaryResult(None, None, None)

    absolute_timestamps = [
        _as_utc(measurement.ts_utc)
        for measurement in measurements
        if measurement.ts_utc is not None
    ]
    end = max(absolute_timestamps, default=origin)
    return TemporalBoundaryResult(origin, end, "absolute")


def _elapsed_hours(ts_column, origin_ts_utc: datetime):
    """Build the PostgreSQL expression for elapsed hours from one absolute origin."""
    return func.extract("epoch", ts_column - origin_ts_utc) / 3600.0


def _projected_ts_utc(hours_column, origin_ts_utc: datetime):
    """Build the PostgreSQL expression placing relative hours on an absolute origin."""
    return literal(origin_ts_utc, TIMESTAMP(timezone=True)) + hours_column * text(
        "INTERVAL '1 hour'"
    )


def _phase_bound_hours(
    own_ts_column,
    own_hours_column,
    other_ts_column,
    other_hours_column,
    origin_ts_utc: datetime,
):
    """Restate one phase bound so both bounds of a phase stay in the same frame.

    ``chk_process_phases_time_order`` compares the two relative bounds, so a
    bound with no timestamp of its own has to move by exactly the distance its
    partner moved rather than staying where it was.
    """
    return case(
        (own_ts_column.is_not(None), _elapsed_hours(own_ts_column, origin_ts_utc)),
        (
            and_(
                other_ts_column.is_not(None),
                other_hours_column.is_not(None),
                own_hours_column.is_not(None),
            ),
            own_hours_column
            + (_elapsed_hours(other_ts_column, origin_ts_utc) - other_hours_column),
        ),
        else_=own_hours_column,
    )


def _out_of_frame(stored_column, computed_expression):
    """Select only rows whose stored hours differ from the frame's, so counts mean movement."""
    return or_(
        and_(stored_column.is_(None), computed_expression.is_not(None)),
        func.abs(stored_column - computed_expression) > 1e-9,
    )


def _relative_frame_source_ids(run_id):
    """Sources of one run whose parsed time never left the file's own relative frame."""
    return select(DataSource.id).where(
        DataSource.run_id == run_id,
        DataSource.origin_provenance == DataSourceOriginProvenance.RELATIVE_FRAME,
    )


def _absolute_source_ids(run_id):
    """Sources of one run whose rows carry timestamps the file itself supplied."""
    return select(DataSource.id).where(
        DataSource.run_id == run_id,
        or_(
            DataSource.origin_provenance.is_(None),
            DataSource.origin_provenance != DataSourceOriginProvenance.RELATIVE_FRAME,
        ),
    )


def _relative_frame_normalized_ids(run_id):
    """Normalized rows of one run that stand in a relative frame, keyed for curated lookups."""
    return select(MeasurementNormalized.id).where(
        MeasurementNormalized.data_source_id.in_(_relative_frame_source_ids(run_id))
    )


def _execute_all(session: Session, statements) -> int:
    """Run set-based statements in order and total the rows they touched."""
    return sum(
        session.execute(statement.execution_options(synchronize_session=False)).rowcount
        for statement in statements
    )


def rebase_timestamp_measurements(
    session: Session,
    run: Run,
    origin_ts_utc: datetime,
) -> int:
    """Restate elapsed hours from the absolute instant every affected row already carries.

    Covers all three measurement layers plus process phases and samples, because
    the frontend reads the relative value in preference to the absolute one and
    would otherwise plot a phase or a sample in the pre-rebase frame.
    """
    absolute_sources = _absolute_source_ids(run.id)
    relative_normalized = _relative_frame_normalized_ids(run.id)
    raw_hours = _elapsed_hours(MeasurementRaw.ts_utc, origin_ts_utc)
    normalized_hours = _elapsed_hours(MeasurementNormalized.ts_utc, origin_ts_utc)
    curated_hours = _elapsed_hours(Measurement.ts_utc, origin_ts_utc)
    phase_start_hours = _phase_bound_hours(
        ProcessPhase.start_ts_utc,
        ProcessPhase.start_time_hours,
        ProcessPhase.end_ts_utc,
        ProcessPhase.end_time_hours,
        origin_ts_utc,
    )
    phase_end_hours = _phase_bound_hours(
        ProcessPhase.end_ts_utc,
        ProcessPhase.end_time_hours,
        ProcessPhase.start_ts_utc,
        ProcessPhase.start_time_hours,
        origin_ts_utc,
    )
    sample_hours = _elapsed_hours(Sample.sample_ts_utc, origin_ts_utc)
    return _execute_all(
        session,
        (
            update(MeasurementRaw)
            .where(
                MeasurementRaw.data_source_id.in_(absolute_sources),
                MeasurementRaw.ts_utc.is_not(None),
                _out_of_frame(MeasurementRaw.time_hours, raw_hours),
            )
            .values(time_hours=raw_hours),
            update(MeasurementNormalized)
            .where(
                MeasurementNormalized.data_source_id.in_(absolute_sources),
                MeasurementNormalized.ts_utc.is_not(None),
                _out_of_frame(MeasurementNormalized.time_hours, normalized_hours),
            )
            .values(time_hours=normalized_hours),
            update(Measurement)
            .where(
                Measurement.run_id == run.id,
                Measurement.ts_utc.is_not(None),
                Measurement.normalized_measurement_id.is_not(None),
                Measurement.normalized_measurement_id.not_in(relative_normalized),
                _out_of_frame(Measurement.time_hours, curated_hours),
            )
            .values(time_hours=curated_hours),
            update(ProcessPhase)
            .where(
                ProcessPhase.run_id == run.id,
                or_(
                    ProcessPhase.start_ts_utc.is_not(None),
                    ProcessPhase.end_ts_utc.is_not(None),
                ),
                or_(
                    _out_of_frame(ProcessPhase.start_time_hours, phase_start_hours),
                    _out_of_frame(ProcessPhase.end_time_hours, phase_end_hours),
                ),
            )
            .values(
                start_time_hours=phase_start_hours,
                end_time_hours=phase_end_hours,
            ),
            update(Sample)
            .where(
                Sample.run_id == run.id,
                Sample.sample_ts_utc.is_not(None),
                _out_of_frame(Sample.sample_time_hours, sample_hours),
            )
            .values(sample_time_hours=sample_hours),
        ),
    )


def project_relative_frame_timestamps(
    session: Session,
    run: Run,
    origin_ts_utc: datetime,
) -> int:
    """Give relative-frame rows the absolute instants a declared origin implies.

    A declared origin is the physical anchor the run-time-origin contract
    section allows, so ``origin + time_hours`` is the instant of a row whose file
    never supplied one, recorded with ``time_source = 'projected'``. Elapsed
    hours stay authoritative and are never rewritten here, which is why
    re-running this after a reprocess reproduces the same ``ts_utc``.

    ``measurements_raw`` has no ``time_source`` column, so only the normalized
    and curated layers carry the marker.
    """
    relative_sources = _relative_frame_source_ids(run.id)
    relative_normalized = _relative_frame_normalized_ids(run.id)
    raw_ts = _projected_ts_utc(MeasurementRaw.time_hours, origin_ts_utc)
    normalized_ts = _projected_ts_utc(MeasurementNormalized.time_hours, origin_ts_utc)
    curated_ts = _projected_ts_utc(Measurement.time_hours, origin_ts_utc)
    return _execute_all(
        session,
        (
            update(MeasurementRaw)
            .where(
                MeasurementRaw.data_source_id.in_(relative_sources),
                MeasurementRaw.time_hours.is_not(None),
                MeasurementRaw.ts_utc.is_distinct_from(raw_ts),
            )
            .values(ts_utc=raw_ts),
            update(MeasurementNormalized)
            .where(
                MeasurementNormalized.data_source_id.in_(relative_sources),
                MeasurementNormalized.time_hours.is_not(None),
                or_(
                    MeasurementNormalized.ts_utc.is_distinct_from(normalized_ts),
                    MeasurementNormalized.time_source.is_distinct_from(PROJECTED_TIME_SOURCE),
                ),
            )
            .values(ts_utc=normalized_ts, time_source=PROJECTED_TIME_SOURCE),
            # Selected through lineage, never by a NULL normalized_measurement_id:
            # that foreign key is ON DELETE SET NULL, so NULL means the lineage
            # was cut, not that the row stands in a relative frame. A row with no
            # lineage is touched by neither the projection nor the rebase.
            update(Measurement)
            .where(
                Measurement.run_id == run.id,
                Measurement.normalized_measurement_id.in_(relative_normalized),
                or_(
                    Measurement.ts_utc.is_distinct_from(curated_ts),
                    Measurement.time_source.is_distinct_from(PROJECTED_TIME_SOURCE),
                ),
            )
            .values(ts_utc=curated_ts, time_source=PROJECTED_TIME_SOURCE),
        ),
    )


def refresh_run_temporal_boundaries(
    session: Session,
    run: Run,
    *,
    dry_run: bool = False,
    log: logging.Logger | None = None,
) -> TemporalBoundaryResult:
    """Derive run boundaries from its persisted origin and absolute measurement end."""
    max_ts_utc = session.execute(
        select(func.max(Measurement.ts_utc)).where(Measurement.run_id == run.id)
    ).scalar_one()
    measurements = () if max_ts_utc is None else (_TimestampOnly(max_ts_utc),)
    result = derive_run_temporal_boundaries(
        measurements,
        run.origin_ts_utc,
        run_id=str(run.id),
        log=log,
    )
    if not dry_run:
        run.run_start_ts_utc = result.start_ts_utc
        run.run_end_ts_utc = result.end_ts_utc
    return result


def synchronize_derived_run_origin(
    session: Session,
    run: Run,
    candidate_ts_utc: datetime,
) -> RunOriginResult:
    """Advance a run's derived origin to an earlier candidate, preserving declared origins.

    The caller holds the run row lock, because the rebase this may trigger and
    the revision bump that publishes it must be one transaction.
    """
    candidate = _as_utc(candidate_ts_utc)
    if candidate is None:
        raise ValueError("A derived run origin candidate must be a timestamp")

    previous = _as_utc(run.origin_ts_utc)
    # Only an origin that moves backwards over rows already in another frame
    # needs a rebase; the first origin a run gets is the base its own rows were
    # just parsed against.
    advanced = (
        previous is not None
        and run.origin_kind == RunOriginKind.DERIVED
        and candidate < previous
    )
    if previous is None or advanced:
        run.origin_ts_utc = candidate
        run.origin_kind = RunOriginKind.DERIVED

    origin = _as_utc(run.origin_ts_utc)
    if origin is None:
        raise ValueError(f"Run {run.id} has no origin after timestamp synchronization")
    rows_rebased = rebase_timestamp_measurements(session, run, origin) if advanced else 0
    return RunOriginResult(origin, previous != origin, rows_rebased)


def declare_run_origin(
    session: Session,
    run: Run,
    origin_ts_utc: datetime,
) -> RunOriginResult:
    """Declare an operator origin and align every row of the run to it.

    Takes the run row lock itself, because the rebase and the revision bump that
    publishes it have to be one transaction whichever caller asked for the
    declaration.
    """
    origin = _as_utc(origin_ts_utc)
    if origin is None:
        raise ValueError("A declared run origin must be a timestamp")
    session.execute(select(Run.id).where(Run.id == run.id).with_for_update()).scalar_one()
    changed = _as_utc(run.origin_ts_utc) != origin or run.origin_kind != RunOriginKind.DECLARED
    run.origin_ts_utc = origin
    run.origin_kind = RunOriginKind.DECLARED
    rows_rebased = rebase_timestamp_measurements(session, run, origin)
    rows_rebased += project_relative_frame_timestamps(session, run, origin)
    refresh_run_temporal_boundaries(session, run)
    return RunOriginResult(origin, changed, rows_rebased)


def publish_run_time_frame(
    session: Session,
    run_id,
    candidate_ts_utc: datetime | None,
) -> RunTimeFramePublication:
    """Move one run's persisted time frame onto a generation that already succeeded.

    Ingestion parses against the origin it read but writes none of it, so this is
    the only place a failed attempt could otherwise have left the run rebased
    against rows it never published.
    """
    run = session.execute(select(Run).where(Run.id == run_id).with_for_update()).scalar_one()
    origin_result = (
        synchronize_derived_run_origin(session, run, candidate_ts_utc)
        if candidate_ts_utc is not None
        else None
    )
    rows_projected = (
        project_relative_frame_timestamps(session, run, _as_utc(run.origin_ts_utc))
        if run.origin_kind == RunOriginKind.DECLARED
        else 0
    )
    refresh_run_temporal_boundaries(session, run, log=logger)
    session.flush()
    return RunTimeFramePublication(
        origin_ts_utc=_as_utc(run.origin_ts_utc),
        origin_changed=origin_result.changed if origin_result else False,
        rows_rebased=origin_result.rows_rebased if origin_result else 0,
        rows_projected=rows_projected,
    )
