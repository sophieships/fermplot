"""Persist one run origin and keep every timestamp-shaped measurement in its frame."""

import logging
import math
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import (
    ColumnElement,
    Row,
    SQLColumnExpression,
    Text,
    Update,
    and_,
    bindparam,
    case,
    func,
    or_,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import ARRAY, TIMESTAMP
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import Case

from app.core.elapsed import elapsed_hours, project_instant
from app.core.quality import DEFAULT_QUALITY_FILTER
from app.db.elapsed import elapsed_hours_sql
from app.db.note_pins import rebase_time_pins
from app.db.results import affected_rows
from app.models.domain import (
    CHANNEL_QUALITY_CODES,
    DataSource,
    DataSourceOriginProvenance,
    ProcessPhase,
    Run,
    RunOriginKind,
    Sample,
)
from app.services.run_event_times import project_events
from app.services.run_origin_sample_hours import refuse_disagreeing_sample_hours

logger = logging.getLogger(__name__)

# The instant is derived from the run's declared origin, not read from the file,
# and a reader that plots wall clock needs to be able to tell the two apart.
PROJECTED_TIME_SOURCE = "projected"

_SOURCES = bindparam("sources", type_=ARRAY(PG_UUID(as_uuid=True)))
_ORIGIN = bindparam("origin", type_=TIMESTAMP(timezone=True))
_MICROSECOND = timedelta(microseconds=1)
_CHANNEL = bindparam("channel_id", type_=PG_UUID(as_uuid=True))
# A rebase leaves a point whose hours are within this of its instant where it is.
_FRAME_TOLERANCE_HOURS = 1e-9

# A point moves on the rule a phase or sample moves on (_out_of_frame). The divisor is
# float8 because elapsed_hours_sql binds 3600.0 as one; dividing the numeric epoch by a
# numeric 3600 rounds differently from the phases and samples.
_REBASE_CHANNELS = text(
    """
    UPDATE measurement_channels AS c
    SET time_hours = moved.hours, first_time_hours = moved.first_hours,
        last_time_hours = moved.last_hours, last_value = moved.last_value
    FROM (
        SELECT c.id, array_agg(p.hours ORDER BY p.n) AS hours,
               min(p.hours) AS first_hours, max(p.hours) AS last_hours,
               (array_agg(p.value ORDER BY p.hours DESC, p.row_index DESC)
                   FILTER (WHERE coalesce(p.condition, 0) = 0))[1] AS last_value,
               count(*) FILTER (WHERE p.moved) AS points
        FROM measurement_channels AS c
        CROSS JOIN LATERAL (
            SELECT u.n, u.value, u.row_index, u.condition, m.moved,
                   CASE WHEN m.moved THEN f.hours ELSE u.hours END AS hours
            FROM unnest(c.ts_utc, c.time_hours, c.value, c.row_index, c.value_condition)
                WITH ORDINALITY AS u(ts, hours, value, row_index, condition, n)
            CROSS JOIN LATERAL (
                SELECT extract(epoch FROM u.ts - :origin) / CAST(3600.0 AS float8) AS hours
            ) AS f
            CROSS JOIN LATERAL (SELECT abs(u.hours - f.hours) > 1e-9 AS moved) AS m
        ) AS p
        WHERE c.data_source_id = ANY(:sources) AND c.ts_utc IS NOT NULL
        GROUP BY c.id
    ) AS moved
    WHERE c.id = moved.id AND c.time_hours IS DISTINCT FROM moved.hours
    RETURNING moved.points
    """
).bindparams(_SOURCES, _ORIGIN)

_PROJECT_CHANNELS = text(
    """
    UPDATE measurement_channels SET ts_utc = NULL, time_source = :projected
    WHERE data_source_id = ANY(:sources)
      AND (ts_utc IS NOT NULL OR time_source IS DISTINCT FROM :projected)
    RETURNING point_count
    """
).bindparams(_SOURCES)

# A settled channel holds only good points and no person changed one, so its latest
# default-quality hour is its last hour and no array is opened for it.
_CHANNEL_ENDS = text(
    """
    SELECT c.id, c.last_time_hours, c.time_source, c.ts_utc IS NOT NULL AS stamped,
           c.quality IS NULL AND NOT EXISTS (
               SELECT FROM measurement_point_overrides AS o
               WHERE o.data_source_id = c.data_source_id AND o.column_name = c.column_name
           ) AS settled
    FROM measurement_channels AS c
    WHERE c.run_id = :run_id
    ORDER BY c.last_time_hours DESC
    """
).bindparams(bindparam("run_id", type_=PG_UUID(as_uuid=True)))

_LATEST_INSTANT = text(
    """
    SELECT max(u.ts)
    FROM measurement_channels AS c CROSS JOIN LATERAL unnest(c.ts_utc) AS u(ts)
    WHERE c.id = :channel_id
    """
).bindparams(_CHANNEL)

# The quality of a point is the one the latest applied action that set it left
# (docs/contracts/measurement-rw.md, "Point overrides").
_LATEST_DEFAULT_QUALITY_HOURS = text(
    """
    SELECT max(p.hours)
    FROM measurement_channels AS c
    CROSS JOIN LATERAL unnest(c.time_hours, c.row_index, c.quality)
        AS p(hours, row_index, quality)
    LEFT JOIN LATERAL (
        SELECT o.quality
        FROM measurement_point_overrides AS o
        JOIN curation_actions AS a ON a.id = o.curation_action_id
        WHERE o.workspace_id = c.workspace_id AND o.data_source_id = c.data_source_id
          AND o.column_name = c.column_name AND o.row_index = p.row_index
          AND o.quality IS NOT NULL AND a.status = 'applied'
        ORDER BY a.created_at DESC, a.id DESC
        LIMIT 1
    ) AS o ON true
    WHERE c.id = :channel_id AND p.hours <> 'NaN'
      AND coalesce(CAST(o.quality AS text), (:codes)[coalesce(p.quality, 0) + 1])
          = ANY(:kept)
    """
).bindparams(
    _CHANNEL,
    bindparam("codes", list(CHANNEL_QUALITY_CODES), type_=ARRAY(Text)),
    bindparam("kept", list(DEFAULT_QUALITY_FILTER), type_=ARRAY(Text)),
)


@dataclass(frozen=True)
class TemporalBoundaryResult:
    """Derived absolute run boundaries."""

    start_ts_utc: datetime | None
    end_ts_utc: datetime | None


@dataclass(frozen=True)
class RunOriginResult:
    """Outcome of moving one run onto an origin: the origin, and what it restated.

    ``rows_rebased`` counts points, process phases and samples.
    """

    origin_ts_utc: datetime
    changed: bool
    rows_rebased: int


def _as_utc(value: datetime | None) -> datetime | None:
    """Normalize datetimes to timezone-aware UTC values."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _phase_bound_hours(
    own_ts_column: SQLColumnExpression[datetime | None],
    own_hours_column: SQLColumnExpression[float | None],
    other_ts_column: SQLColumnExpression[datetime | None],
    other_hours_column: SQLColumnExpression[float | None],
    origin_ts_utc: datetime,
) -> Case[float | None]:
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


def _out_of_frame(
    stored_column: SQLColumnExpression[float | None],
    computed_expression: SQLColumnExpression[float | None],
) -> ColumnElement[bool]:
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

    absolute: list[UUID]
    relative: list[UUID]


def phase_audit_payload(phase: ProcessPhase) -> dict[str, object]:
    """Include supplied bounds even when the current run clock masks an edit."""
    return {
        "run_id": str(phase.run_id),
        "phase_type": phase.phase_type,
        "start_event_id": str(phase.start_event_id) if phase.start_event_id else None,
        "end_event_id": str(phase.end_event_id) if phase.end_event_id else None,
        "start_ts_utc": str(phase.start_ts_utc) if phase.start_ts_utc else None,
        "end_ts_utc": str(phase.end_ts_utc) if phase.end_ts_utc else None,
        "start_time_hours": phase.start_time_hours,
        "end_time_hours": phase.end_time_hours,
        "supplied_start_hours": phase.supplied_start_hours,
        "supplied_end_hours": phase.supplied_end_hours,
        "description": phase.description,
        "metadata": phase.phase_metadata,
    }


def _run_sources(session: Session, run_id: UUID) -> _RunSources:
    """Read one run's source identifiers, split by origin provenance."""
    rows = session.execute(
        select(DataSource.id, DataSource.origin_provenance).where(DataSource.run_id == run_id)
    ).all()
    relative = [
        row.id for row in rows if row.origin_provenance == DataSourceOriginProvenance.RELATIVE_FRAME
    ]
    absolute = [
        row.id for row in rows if row.origin_provenance != DataSourceOriginProvenance.RELATIVE_FRAME
    ]
    return _RunSources(absolute=absolute, relative=relative)


def _execute_all(session: Session, statements: Iterable[Update]) -> int:
    """Run set-based statements in order and total the rows they touched."""
    return sum(
        affected_rows(session.execute(statement.execution_options(synchronize_session=False)))
        for statement in statements
    )


def rebase_timestamp_measurements(
    session: Session,
    run: Run,
    origin_ts_utc: datetime,
    previous: datetime | None,
    *,
    first_import: bool = False,
) -> int:
    """Restate elapsed hours from the absolute instant every affected point already carries.

    Covers channel rows plus process phases and samples, because the frontend reads the
    relative value in preference to the absolute one and would otherwise plot a phase or
    a sample in the pre-rebase frame.
    """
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
    if previous is not None and previous != origin_ts_utc:
        session.execute(rebase_time_pins(run.id, elapsed_hours(previous, origin_ts_utc)))
    # On first publication the parser has already measured every channel on this origin.
    moved = 0
    if not first_import:
        moved = sum(
            session.execute(
                _REBASE_CHANNELS,
                {"sources": _run_sources(session, run.id).absolute, "origin": origin_ts_utc},
            ).scalars()
        )
    return moved + _execute_all(
        session,
        (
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
                Sample.sample_time_hours.is_(None)
                if first_import
                else _out_of_frame(Sample.sample_time_hours, sample_hours),
            )
            .values(sample_time_hours=sample_hours),
        ),
    )


def project_relative_frame_timestamps(session: Session, run: Run) -> int:
    """Mark the channel rows of relative-frame sources as projected onto a declared origin.

    A declared origin is the physical anchor the run-time-origin contract section
    allows, so ``origin + time_hours`` is the instant of a point whose file never
    supplied one. A projected channel row stores no instants: the readers derive each
    one from the run origin, so a later origin needs no rewrite. Elapsed hours stay
    authoritative and are never rewritten here.
    """
    points = session.execute(
        _PROJECT_CHANNELS,
        {"sources": _run_sources(session, run.id).relative, "projected": PROJECTED_TIME_SOURCE},
    ).scalars()
    return sum(points)


def _latest_default_quality_hours(session: Session, run: Run) -> float | None:
    """Return the run's largest good or suspect hour after point overrides.

    No point of a channel is later than the channel's last hour, so a channel is opened
    only while its last hour is above the best answer found so far.
    """
    session.flush()
    ends = session.execute(_CHANNEL_ENDS, {"run_id": run.id}).all()
    best = max(
        (end.last_time_hours for end in ends if _is_settled(end)),
        default=None,
    )
    for end in ends:
        if _is_settled(end):
            continue
        if best is not None and end.last_time_hours <= best:
            break
        found = session.execute(_LATEST_DEFAULT_QUALITY_HOURS, {"channel_id": end.id}).scalar_one()
        if found is not None and (best is None or found > best):
            best = found
    return best


def _is_settled(end: Row[UUID, float, str, bool, bool]) -> bool:
    return end.settled and not math.isnan(end.last_time_hours)


def _latest_instant(session: Session, run: Run, origin: datetime) -> datetime | None:
    """Return the run's latest instant of any quality, stored or projected.

    A stored instant is at most the frame tolerance after ``origin`` plus the point's
    hours, so a channel's instants are opened only while that bound on its last hour is
    after the best answer found so far. The bound adds a microsecond because an instant
    is rounded to one.
    """
    ends = session.execute(_CHANNEL_ENDS, {"run_id": run.id}).all()
    projected = [
        end.last_time_hours
        for end in ends
        if not end.stamped
        and end.time_source == PROJECTED_TIME_SOURCE
        and not math.isnan(end.last_time_hours)
    ]
    best = project_instant(max(projected), origin) if projected else None
    for end in ends:
        if not end.stamped:
            continue
        last = end.last_time_hours
        if (
            best is not None
            and not math.isnan(last)
            and project_instant(last + _FRAME_TOLERANCE_HOURS, origin) + _MICROSECOND <= best
        ):
            break
        found = _as_utc(session.execute(_LATEST_INSTANT, {"channel_id": end.id}).scalar_one())
        if found is not None and (best is None or found > best):
            best = found
    return best


def refresh_run_temporal_boundaries(
    session: Session,
    run: Run,
    *,
    dry_run: bool = False,
    log: logging.Logger | None = None,
) -> TemporalBoundaryResult:
    """Restate a run's boundaries as its origin and its latest absolute measurement.

    The duration is measured from 0 h: from the origin to the latest timestamped
    point of any quality for a run with an origin, and the latest good or suspect
    ``time_hours`` for a run without one, after point overrides. A negative duration
    means the inputs disagree and is stored as NULL.
    """
    origin = _as_utc(run.origin_ts_utc)
    if origin is None:
        (log or logger).warning(
            "Run %s has no absolute origin; leaving temporal boundaries NULL",
            run.id,
        )
        result = TemporalBoundaryResult(None, None)
        duration_hours = _latest_default_quality_hours(session, run)
    else:
        max_ts_utc = _latest_instant(session, run, origin)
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
    *,
    replacing: bool = False,
) -> RunOriginResult:
    """Advance a run's derived origin to an earlier candidate, preserving declared origins.

    The caller holds the run row lock, because the rebase this may trigger and
    the revision bump that publishes it must be one transaction.

    Raises:
        RunOriginHoursDisagree: A first import conflicts with a stored sample whose supplied
            hours disagree with the candidate. The run is left without one.
    """
    candidate = _as_utc(candidate_ts_utc)
    if candidate is None:
        raise ValueError("A derived run origin candidate must be a timestamp")

    previous = _as_utc(run.origin_ts_utc)
    advanced = (
        previous is not None and run.origin_kind == RunOriginKind.DERIVED and candidate < previous
    )
    if previous is None and not replacing:
        refuse_disagreeing_sample_hours(session, run.id, candidate)
    if previous is None or advanced:
        project_events(session, run, candidate)
        run.origin_ts_utc = candidate
        run.origin_kind = RunOriginKind.DERIVED.value

    origin = _as_utc(run.origin_ts_utc)
    if origin is None:
        raise ValueError(f"Run {run.id} has no origin after timestamp synchronization")
    rows_rebased = 0
    if advanced or previous is None:
        rows_rebased = rebase_timestamp_measurements(
            session, run, origin, previous, first_import=previous is None and not replacing
        )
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
    previous = _as_utc(run.origin_ts_utc)
    changed = previous != origin or run.origin_kind != RunOriginKind.DECLARED
    if changed:
        project_events(session, run, origin)
    run.origin_ts_utc = origin
    run.origin_kind = RunOriginKind.DECLARED.value
    rows_rebased = rebase_timestamp_measurements(session, run, origin, previous)
    rows_rebased += project_relative_frame_timestamps(session, run)
    refresh_run_temporal_boundaries(session, run)
    return RunOriginResult(origin, changed, rows_rebased)
