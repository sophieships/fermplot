"""Withdraw or reinstate one source without reparsing or changing cell identities."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import case, delete, func, or_, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.clock import utc_now
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import (
    AssayResult,
    DataSource,
    DataSourceKind,
    MeasurementChannel,
    ProcessPhase,
    RemovedSourceRow,
    Run,
    RunEvent,
    RunOriginKind,
    Sample,
    SampleImport,
)
from app.services.event_import import event_protections
from app.services.run_event_times import project_events
from app.services.run_temporal_boundaries import (
    project_relative_frame_timestamps,
    rebase_timestamp_measurements,
    refresh_run_temporal_boundaries,
)
from app.services.source_sample_fields import reconcile_imports

# Restore parents first. Never build identifiers from stored payloads or requests.
_TABLES = ("samples", "sample_imports", "assay_results", "measurement_channels")


def take_out(db: Session, source: DataSource) -> tuple[int, list[str]]:
    """Save the actual generation, including corrections, outside all live read paths."""
    args = {"source": source.id, "workspace": source.workspace_id}
    if source.source_kind == DataSourceKind.EVENTS:
        events = list(
            db.scalars(
                select(RunEvent)
                .where(
                    RunEvent.run_id == source.run_id,
                    RunEvent.import_source["filename"].as_string() == source.source_name,
                )
                .with_for_update()
            )
        )
        if event_protections(db, source.workspace_id, events, keep_edits=False):
            raise Refusal(
                RefusalKind.CONFLICT,
                "event_file_protected",
                message="These events are linked to phases, samples or saved responses. "
                "Check the links first.",
            )
        db.execute(
            text("""
          WITH removed AS (DELETE FROM run_events WHERE id = ANY(:ids) RETURNING *)
          INSERT INTO removed_source_rows
          SELECT :source,'run_events',r.id,:workspace,to_jsonb(r) FROM removed r
        """),
            {**args, "ids": [e.id for e in events]},
        )
        source.removed_at = utc_now()
        db.flush()
        return 0, []
    changes = reconcile_imports(db, source, returning=False)
    # Two imports may share a physical sample and be restored in either order.
    db.execute(
        text("""
        INSERT INTO removed_source_rows
        SELECT :source, 'samples', s.id, :workspace, to_jsonb(s)
        FROM samples s JOIN sample_imports i ON s.id = i.sample_id
        WHERE i.data_source_id = :source AND s.source_type = 'csv_upload'
        FOR UPDATE OF s
    """),
        args,
    )
    # All copies of a physical sample must see its last corrections, irrespective of
    # the order of restoration. Each import replays only its own supplied fields.
    db.execute(
        text("""
        UPDATE removed_source_rows h SET payload = to_jsonb(s)
        FROM samples s JOIN sample_imports i ON s.id = i.sample_id
        WHERE i.data_source_id = :source AND h.row_id = s.id AND h.kind = 'samples'
          AND h.workspace_id = :workspace
          AND NOT EXISTS (SELECT FROM sample_imports other WHERE other.sample_id=s.id
                          AND other.data_source_id <> :source)
    """),
        args,
    )
    for table in reversed(_TABLES[1:]):
        key = "sample_id" if table == "sample_imports" else "id"
        db.execute(
            text(f"""
            WITH removed AS (DELETE FROM {table} WHERE data_source_id = :source RETURNING *)
            INSERT INTO removed_source_rows
            SELECT :source, '{table}', r.{key}, :workspace, to_jsonb(r) FROM removed r
        """),
            args,
        )
    db.execute(
        text("""
        DELETE FROM samples s USING removed_source_rows r
        WHERE r.data_source_id = :source AND r.kind = 'samples' AND r.row_id = s.id
        AND NOT EXISTS (SELECT FROM sample_imports WHERE sample_id = s.id)
        AND NOT EXISTS (SELECT FROM assay_results WHERE sample_id = s.id)
    """),
        args,
    )
    source.removed_at = utc_now()
    db.flush()
    if not changes:
        return 0, []
    remaining = db.scalars(select(Sample.id).where(Sample.id.in_(changes.keys()))).all()
    return len(remaining), sorted({key for sid in remaining for key in changes[sid]})


def put_back(db: Session, source: DataSource) -> None:
    """Reinstate exactly the withdrawn records, keeping any still-live shared sample."""
    if db.scalar(
        select(DataSource.id).where(
            DataSource.run_id == source.run_id,
            (
                (DataSource.source_kind == DataSourceKind.EVENTS)
                & (DataSource.source_name == source.source_name)
            )
            if source.source_kind == DataSourceKind.EVENTS
            else DataSource.checksum == source.checksum,
            DataSource.removed_at.is_(None),
        )
    ):
        raise Refusal(
            RefusalKind.CONFLICT,
            "source_already_present",
            message="This file is already in the run. Take that copy out first.",
        )
    if (
        db.scalar(
            select(RemovedSourceRow.row_id)
            .where(RemovedSourceRow.data_source_id == source.id)
            .limit(1)
        )
        is None
    ):
        raise Refusal(
            RefusalKind.CONFLICT,
            "no_saved_readings",
            message="This version never imported. Check the file and try again.",
        )
    try:
        source.removed_at = None
        db.flush()
        for model in (RunEvent, Sample, SampleImport, AssayResult, MeasurementChannel):
            table = model.__tablename__
            keys = db.scalar(
                text("""
                SELECT ARRAY(SELECT jsonb_object_keys(r.payload))
                FROM removed_source_rows r WHERE data_source_id=:source AND kind=:kind LIMIT 1
            """),
                {"source": source.id, "kind": table},
            )
            if not keys:
                continue
            # Every row of a source and table was held in one statement. Only model
            # columns can enter SQL. New columns receive their migration defaults.
            names = [f'"{col.name}"' for col in model.__table__.columns if col.name in keys]
            columns = ", ".join(names)
            values = ", ".join(f"restored.{name}" for name in names)
            conflict = "ON CONFLICT (id) DO NOTHING" if table == "samples" else ""
            db.execute(
                text(f"""
                INSERT INTO {table} ({columns})
                SELECT {values} FROM removed_source_rows r
                CROSS JOIN LATERAL jsonb_populate_record(NULL::{table}, r.payload) restored
                WHERE r.data_source_id = :source AND r.workspace_id = :workspace AND r.kind = :kind
                {conflict}
            """),
                {"source": source.id, "workspace": source.workspace_id, "kind": table},
            )
        reconcile_imports(db, source, returning=True)
    except IntegrityError as exc:
        raise Refusal(
            RefusalKind.CONFLICT,
            "source_restore_conflict",
            message="The saved rows conflict with current data. Check sample codes and links.",
        ) from exc
    db.execute(delete(RemovedSourceRow).where(RemovedSourceRow.data_source_id == source.id))


def _earliest(db: Session, run_id: UUID) -> datetime | None:
    return db.scalar(
        text("""
        SELECT min(coalesce((j.step_details->'parse'->>'origin_candidate_ts_utc')::timestamptz,
                            (SELECT min(t) FROM unnest(c.ts_utc) t)))
        FROM measurement_channels c JOIN ingestion_jobs j ON j.id = c.ingestion_job_id
        WHERE c.run_id = :run AND c.ts_utc IS NOT NULL
    """),
        {"run": run_id},
    )


def refresh_frame(db: Session, run: Run) -> None:
    """Allow a derived zero to move later or disappear when its oldest file leaves."""
    previous = run.origin_ts_utc
    if run.origin_kind != RunOriginKind.DECLARED:
        origin = _earliest(db, run.id)
        if origin is None:
            supplied = (
                select(SampleImport.reported["sample_time_hours"].as_float())
                .where(
                    SampleImport.sample_id == Sample.id,
                    SampleImport.reported["sample_time_hours"].as_float().is_not(None),
                )
                .limit(1)
                .scalar_subquery()
            )
            corrected = Sample.correction_history.path_exists(
                text("""'$[*].after.sample_time_hours'::jsonpath""")
            )
            db.execute(
                update(Sample)
                .where(Sample.run_id == run.id, Sample.sample_ts_utc.is_not(None))
                .values(
                    sample_time_hours=case(
                        (corrected, Sample.manual_time_hours),
                        else_=func.coalesce(Sample.manual_time_hours, supplied),
                    )
                )
            )
            if previous is not None:
                db.execute(
                    update(ProcessPhase)
                    .where(
                        ProcessPhase.run_id == run.id,
                        or_(
                            ProcessPhase.start_ts_utc.is_not(None),
                            ProcessPhase.end_ts_utc.is_not(None),
                        ),
                    )
                    .values(
                        start_time_hours=ProcessPhase.supplied_start_hours,
                        end_time_hours=ProcessPhase.supplied_end_hours,
                    )
                )
        run.origin_ts_utc = origin
        run.origin_kind = RunOriginKind.DERIVED.value if origin is not None else None
    else:
        project_relative_frame_timestamps(db, run)
    project_events(db, run, run.origin_ts_utc)
    if run.origin_ts_utc is not None:
        rebase_timestamp_measurements(db, run, run.origin_ts_utc, previous)
    refresh_run_temporal_boundaries(db, run)
    db.flush()
