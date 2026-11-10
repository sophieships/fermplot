"""Persist one run origin and keep every timestamp-shaped measurement in its frame."""

import logging
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import and_, bindparam, case, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import TIMESTAMP
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Session

from app.core.elapsed import elapsed_hours, elapsed_hours_sql, project_instant_sql
from app.core.quality import DEFAULT_QUALITY_FILTER, missing_reading_sql
from app.db.results import affected_rows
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

_SOURCES = bindparam("sources", type_=ARRAY(PG_UUID(as_uuid=True)))

# A point moves exactly when its curated row does (_out_of_frame). The divisor is float8
# because elapsed_hours_sql binds 3600.0 as one; dividing the numeric epoch by a numeric
# 3600 rounds differently from the curated rows.
_REBASE_CHANNELS = text(
    """
    UPDATE measurement_channels AS c
    SET time_hours = moved.hours, first_time_hours = moved.first_hours,
        last_time_hours = moved.last_hours, last_value = moved.last_value
    FROM (
        SELECT c.id, array_agg(p.hours ORDER BY p.n) AS hours,
               min(p.hours) AS first_hours, max(p.hours) AS last_hours,
               (array_agg(p.value ORDER BY p.hours DESC, p.row_index DESC)
                   FILTER (WHERE coalesce(p.condition, 0) = 0))[1] AS last_value
        FROM measurement_channels AS c
        CROSS JOIN LATERAL (
            SELECT u.n, u.value, u.row_index, u.condition,
                   CASE WHEN abs(u.hours - f.hours) > 1e-9 THEN f.hours ELSE u.hours
                   END AS hours
            FROM unnest(c.ts_utc, c.time_hours, c.value, c.row_index, c.value_condition)
                WITH ORDINALITY AS u(ts, hours, value, row_index, condition, n)
            CROSS JOIN LATERAL (
                SELECT extract(epoch FROM u.ts - :origin) / CAST(3600.0 AS float8) AS hours
            ) AS f
        ) AS p
        WHERE c.data_source_id = ANY(:sources) AND c.ts_utc IS NOT NULL
        GROUP BY c.id
    ) AS moved
    WHERE c.id = moved.id AND c.time_hours IS DISTINCT FROM moved.hours
    """
).bindparams(_SOURCES, bindparam("origin", type_=TIMESTAMP(timezone=True)))

_PROJECT_CHANNELS = text(
    """
    UPDATE measurement_channels SET ts_utc = NULL, time_source = :projected
    WHERE data_source_id = ANY(:sources)
      AND (ts_utc IS NOT NULL OR time_source IS DISTINCT FROM :projected)
    """
).bindparams(_SOURCES)


@dataclass(frozen=True)
class TemporalBoundaryResult:
    """Derived absolute run boundaries."""

    start_ts_utc: datetime | None
    end_ts_utc: datetime | None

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


def _as_utc(value: datetime | None) -> datetime | None:
    """Normalize datetimes to timezone-aware UTC values."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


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
        (own_ts_column.is_not(None), elapsed_hours_sql(own_ts_column, origin_ts_utc)),
        (
            and_(
                other_ts_column.is_not(None),
                other_hours_column.is_not(None),
                own_hours_column.is_not(None),
            ),
            own_hours_column
            + (elapsed_hours_sql(other_ts_column, origin_ts_utc) - other_hours_column),
        ),
        else_=own_hours_column,
    )


def _out_of_frame(stored_column, computed_expression):
    """Select only rows whose stored hours differ from the frame's, so counts mean movement."""
    return or_(
        and_(stored_column.is_(None), computed_expression.is_not(None)),
        func.abs(stored_column - computed_expression) > 1e-9,
    )


@dataclass(frozen=True)
class _RunSources:
    """One run's data sources split by whether their parsed time left the file's frame.

    Read as identifiers rather than left as subqueries: PostgreSQL plans a
    correlated ``IN (SELECT ...)`` against a table it has no statistics for, and
    on a freshly migrated database that plan is chosen once and reused for the
    whole load, which turned a corpus import into a ten-minute job.
    """

    absolute: list
    relative: list


def _run_sources(session: Session, run_id) -> _RunSources:
    """Read one run's source identifiers, split by origin provenance."""
    rows = session.execute(
        select(DataSource.id, DataSource.origin_provenance).where(
            DataSource.run_id == run_id
        )
    ).all()
    relative = [
        row.id
        for row in rows
        if row.origin_provenance == DataSourceOriginProvenance.RELATIVE_FRAME
    ]
    absolute = [
        row.id
        for row in rows
        if row.origin_provenance != DataSourceOriginProvenance.RELATIVE_FRAME
    ]
    return _RunSources(absolute=absolute, relative=relative)


def _has_relative_lineage(source_ids: list):
    """Correlate a curated row to its normalized parent by primary key, not by an id set."""
    return (
        select(1)
        .where(
            MeasurementNormalized.id == Measurement.normalized_measurement_id,
            MeasurementNormalized.data_source_id.in_(source_ids),
        )
        .exists()
    )


def _execute_all(session: Session, statements) -> int:
    """Run set-based statements in order and total the rows they touched."""
    return sum(
        affected_rows(session.execute(statement.execution_options(synchronize_session=False)))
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
    sources = _run_sources(session, run.id)
    raw_hours = elapsed_hours_sql(MeasurementRaw.ts_utc, origin_ts_utc)
    normalized_hours = elapsed_hours_sql(MeasurementNormalized.ts_utc, origin_ts_utc)
    curated_hours = elapsed_hours_sql(Measurement.ts_utc, origin_ts_utc)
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
    sample_hours = elapsed_hours_sql(Sample.sample_ts_utc, origin_ts_utc)
    session.execute(_REBASE_CHANNELS, {"sources": sources.absolute, "origin": origin_ts_utc})
    return _execute_all(
        session,
        (
            update(MeasurementRaw)
            .where(
                MeasurementRaw.data_source_id.in_(sources.absolute),
                MeasurementRaw.ts_utc.is_not(None),
                _out_of_frame(MeasurementRaw.time_hours, raw_hours),
            )
            .values(time_hours=raw_hours),
            update(MeasurementNormalized)
            .where(
                MeasurementNormalized.data_source_id.in_(sources.absolute),
                MeasurementNormalized.ts_utc.is_not(None),
                _out_of_frame(MeasurementNormalized.time_hours, normalized_hours),
            )
            .values(time_hours=normalized_hours),
            update(Measurement)
            .where(
                Measurement.run_id == run.id,
                Measurement.ts_utc.is_not(None),
                Measurement.normalized_measurement_id.is_not(None),
                ~_has_relative_lineage(sources.relative),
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
    relative_sources = _run_sources(session, run.id).relative
    raw_ts = project_instant_sql(MeasurementRaw.time_hours, origin_ts_utc)
    normalized_ts = project_instant_sql(MeasurementNormalized.time_hours, origin_ts_utc)
    curated_ts = project_instant_sql(Measurement.time_hours, origin_ts_utc)
    session.execute(
        _PROJECT_CHANNELS, {"sources": relative_sources, "projected": PROJECTED_TIME_SOURCE}
    )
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
                _has_relative_lineage(relative_sources),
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
    """Restate a run's boundaries as its origin and its latest absolute measurement.

    The duration is measured from 0 h: from the origin to the latest timestamped
    measurement of any quality for a run with an origin, and the latest finite good or
    suspect ``time_hours`` for a run without one. A negative duration means the inputs
    disagree and is stored as NULL.
    """
    origin = _as_utc(run.origin_ts_utc)
    if origin is None:
        (log or logger).warning(
            "Run %s has no absolute origin; leaving temporal boundaries NULL",
            run.id,
        )
        result = TemporalBoundaryResult(None, None)
        duration_hours = session.execute(
            select(func.max(Measurement.time_hours)).where(
                Measurement.run_id == run.id,
                Measurement.quality.in_(DEFAULT_QUALITY_FILTER),
                ~missing_reading_sql(Measurement.time_hours),
            )
        ).scalar_one()
    else:
        max_ts_utc = _as_utc(
            session.execute(
                select(func.max(Measurement.ts_utc)).where(Measurement.run_id == run.id)
            ).scalar_one()
        )
        result = TemporalBoundaryResult(origin, max_ts_utc or origin)
        duration_hours = None if max_ts_utc is None else elapsed_hours(max_ts_utc, origin)
    if not dry_run:
        run.run_start_ts_utc = result.start_ts_utc
        run.run_end_ts_utc = result.end_ts_utc
        run.duration_hours = (
            duration_hours if duration_hours is not None and duration_hours >= 0 else None
        )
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
    if previous is None:
        rows_rebased += affected_rows(session.execute(
            update(Sample)
            .where(
                Sample.run_id == run.id,
                Sample.sample_ts_utc.is_not(None),
                Sample.sample_time_hours.is_(None),
            )
            .values(sample_time_hours=elapsed_hours_sql(Sample.sample_ts_utc, origin))
        ))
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
