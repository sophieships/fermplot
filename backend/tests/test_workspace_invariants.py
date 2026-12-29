"""Database-level coverage for workspace and lineage isolation."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from sqlalchemy import Engine, create_engine, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.db.app_role import ensure_app_role
from app.models.domain import (
    AssayResult,
    DataSource,
    IngestionJob,
    MeasurementChannel,
    ProcessPhase,
    ValueCondition,
)
from app.services.acquisitions import ensure_source_segment
from app.services.audit_context import AuditContext
from app.services.ingestion_pipeline import IngestionPipeline, NormalizedPoint
from tests.migration_fixtures import _insert, _psycopg_url, _seed_workspace_graph

pytestmark = pytest.mark.core


def _reject(
    engine: Engine,
    statement: str,
    parameters: Mapping[str, object],
    *,
    sqlstate: str,
) -> None:
    with pytest.raises(IntegrityError) as exc_info:
        with engine.begin() as connection:
            connection.execute(text(statement), parameters)

    assert exc_info.value.orig.sqlstate == sqlstate


def _normalized_points(ids, *, job, source, count, segment):
    return [
        NormalizedPoint(
            job_id=job,
            data_source_id=source,
            acquisition_id=segment.acquisition_id,
            acquisition_source_segment_id=segment.id,
            row_index=i + 1,
            column_name="value",
            measurement_type_id=ids["measurement_type"],
            measurement_type_version=1,
            metric_mapping_id=None,
            time_hours=float(i),
            ts_utc=None,
            time_source="export",
            timezone=None,
            unit_id=None,
            unit_resolution="resolved",
            original_unit_id=None,
            value_numeric=float(i),
            original_value=float(i),
            value_condition=ValueCondition.FINITE,
            quality="good",
        )
        for i in range(count)
    ]


@pytest.mark.integration
@pytest.mark.scale
def test_curate_more_observations_than_bind_parameters(guarded_database):
    engine = create_engine(guarded_database.migration_database_url)
    ids = _seed_workspace_graph(engine)
    with Session(engine) as db:
        segment = ensure_source_segment(
            db,
            db.get(DataSource, ids["source_a"]),
            channel_key="value",
            channel_kind="parser_column",
            coordinate_frame="source_relative",
        )
        points = _normalized_points(
            ids,
            job=ids["job_a"],
            source=ids["source_a"],
            count=65_536,
            segment=segment,
        )
        IngestionPipeline(db)._step_curate(
            db.get(IngestionJob, ids["job_a"]),
            str(ids["run_a"]),
            "UTC",
            str(ids["source_a"]),
            ids["workspace_a"],
            points,
        )
        channels = db.scalars(
            select(MeasurementChannel)
            .where(
                MeasurementChannel.ingestion_job_id == ids["job_a"],
                MeasurementChannel.column_name == "value",
            )
            .order_by(MeasurementChannel.chunk_no)
        ).all()
        assert sum(ch.point_count for ch in channels) == 65_536
        assert {ch.workspace_id for ch in channels} == {ids["workspace_a"]}
        assert [v for ch in channels for v in ch.value] == [float(i) for i in range(65_536)]


@pytest.mark.integration
@pytest.mark.scale
def test_replace_generation_with_more_prior_rows_than_bind_parameters(guarded_database):
    engine = create_engine(guarded_database.migration_database_url)
    ids = _seed_workspace_graph(engine)
    new_job = uuid4()
    with Session(engine) as db:
        previous_job = db.get_one(IngestionJob, ids["job_a"])
        previous_job.status = "running"
        db.flush()
        previous_job.status = "completed"
        previous_job.completed_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
        db.flush()
        db.add(IngestionJob(id=new_job, data_source_id=ids["source_a"]))
        db.flush()
        source_a = db.get_one(DataSource, ids["source_a"])
        next_job = db.get_one(IngestionJob, new_job)
        segment = ensure_source_segment(
            db,
            source_a,
            channel_key="value",
            channel_kind="parser_column",
            coordinate_frame="source_relative",
        )
        pipeline = IngestionPipeline(db)
        pipeline._step_curate(
            previous_job,
            str(ids["run_a"]),
            "UTC",
            str(ids["source_a"]),
            ids["workspace_a"],
            _normalized_points(
                ids, job=ids["job_a"], source=ids["source_a"], count=65_536, segment=segment
            ),
        )
        pipeline._step_curate(
            next_job,
            str(ids["run_a"]),
            "UTC",
            str(ids["source_a"]),
            ids["workspace_a"],
            _normalized_points(ids, job=new_job, source=ids["source_a"], count=2, segment=segment),
        )
        db.flush()

        pipeline._replace_canonical_generation(
            next_job,
            source_a,
            AuditContext(actor_name="replacement-test", source="system"),
        )

        remaining_jobs = set(db.scalars(select(MeasurementChannel.ingestion_job_id)))
        assert remaining_jobs == {new_job, ids["job_b"]}
        assert (
            db.scalar(select(IngestionJob.status).where(IngestionJob.id == ids["job_a"]))
            == "superseded"
        )


@pytest.mark.integration
def test_direct_owner_links_reject_cross_workspace_rows(guarded_database):
    engine = create_engine(guarded_database.migration_database_url)
    ids = _seed_workspace_graph(engine)
    cases = (
        (
            """
            INSERT INTO runs (workspace_id, experiment_id, name)
            VALUES (:workspace, :linked_id, 'Invalid run')
            """,
            ids["experiment_b"],
        ),
        (
            """
            INSERT INTO data_sources (
                workspace_id, run_id, source_type, source_name
            )
            VALUES (:workspace, :linked_id, 'api_import', 'invalid-run')
            """,
            ids["run_b"],
        ),
        (
            """
            INSERT INTO data_sources (
                workspace_id, run_id, uploaded_file_id, source_type, source_name
            )
            VALUES (
                :workspace, :run_a, :linked_id, 'csv_upload', 'invalid-file'
            )
            """,
            ids["file_b"],
        ),
        (
            """
            INSERT INTO measurement_channels (
                workspace_id, run_id, data_source_id, ingestion_job_id,
                acquisition_id, acquisition_source_segment_id, measurement_type_id,
                chunk_no, column_name, unit_resolution, point_count,
                first_time_hours, last_time_hours,
                row_index, time_hours, value
            )
            VALUES (
                :workspace, :linked_id, :source_a, :job_a,
                :acquisition_a, :segment_a, :measurement_type,
                1, 'invalid', 'absent', 1,
                0.0, 0.0,
                ARRAY[0]::integer[], ARRAY[0.0]::double precision[],
                ARRAY[1.0]::double precision[]
            )
            """,
            ids["run_b"],
        ),
        (
            """
            INSERT INTO measurement_channels (
                workspace_id, run_id, data_source_id, ingestion_job_id,
                acquisition_id, acquisition_source_segment_id, measurement_type_id,
                chunk_no, column_name, unit_resolution, point_count,
                first_time_hours, last_time_hours,
                row_index, time_hours, value
            )
            VALUES (
                :workspace, :run_a, :linked_id, :job_a,
                :acquisition_a, :segment_a, :measurement_type,
                1, 'invalid', 'absent', 1,
                0.0, 0.0,
                ARRAY[0]::integer[], ARRAY[0.0]::double precision[],
                ARRAY[1.0]::double precision[]
            )
            """,
            ids["source_b"],
        ),
        (
            """
            INSERT INTO analysis_runs (
                workspace_id, run_id, analysis_type, method_version
            )
            VALUES (:workspace, :linked_id, 'growth', 'invalid-run')
            """,
            ids["run_b"],
        ),
        (
            """
            INSERT INTO curation_actions (
                workspace_id, action_type, actor, reversed_action_id
            )
            VALUES (:workspace, 'reverse_action', 'test', :linked_id)
            """,
            ids["curation_b"],
        ),
        (
            """
            INSERT INTO curation_actions (
                workspace_id, action_type, status, actor, reversed_by_action_id
            )
            VALUES (:workspace, 'mark_invalid', 'reversed', 'test', :linked_id)
            """,
            ids["curation_b"],
        ),
    )
    for statement, linked_id in cases:
        _reject(
            engine,
            statement,
            {
                "workspace": ids["workspace_a"],
                "linked_id": linked_id,
                "run_a": ids["run_a"],
                "source_a": ids["source_a"],
                "job_a": ids["job_a"],
                "acquisition_a": ids["acquisition_a"],
                "segment_a": ids["segment_a"],
                "measurement_type": ids["measurement_type"],
            },
            sqlstate="23503",
        )
    engine.dispose()


@pytest.mark.integration
def test_direct_owner_valid_controls_and_run_delete_restrict(guarded_database):
    engine = create_engine(guarded_database.migration_database_url)
    ids = _seed_workspace_graph(engine)
    with engine.begin() as connection:
        _insert(
            connection,
            """
            INSERT INTO curation_actions (
                workspace_id, action_type, status, actor,
                reversed_action_id, reversed_by_action_id
            )
            VALUES (
                :workspace_id, 'reverse_action', 'reversed', 'test',
                :curation_id, :curation_id
            )
            """,
            workspace_id=ids["workspace_a"],
            curation_id=ids["curation_a"],
        )

    _reject(
        engine,
        "DELETE FROM runs WHERE id = :run_id",
        {"run_id": ids["run_a"]},
        sqlstate="23503",
    )
    engine.dispose()


@pytest.mark.integration
def test_phase_events_follow_run_lineage(guarded_database):
    engine = create_engine(guarded_database.migration_database_url)
    ids = _seed_workspace_graph(engine)
    with engine.begin() as connection:
        _insert(
            connection,
            """
            INSERT INTO process_phases (
                run_id, phase_type, start_event_id, end_event_id
            )
            VALUES (:run_id, 'production', :event_id, :event_id)
            """,
            run_id=ids["run_a"],
            event_id=ids["event_a"],
        )

    for event_column in ("start_event_id", "end_event_id"):
        _reject(
            engine,
            f"""
            INSERT INTO process_phases (
                run_id, phase_type, start_time_hours, {event_column}
            )
            VALUES (:run_id, 'invalid', 0, :event_id)
            """,
            {"run_id": ids["run_a"], "event_id": ids["event_b"]},
            sqlstate="23514",
        )
    engine.dispose()


@pytest.mark.integration
def test_parent_updates_cannot_invalidate_lineage(guarded_database):
    engine = create_engine(guarded_database.migration_database_url)
    ids = _seed_workspace_graph(engine)
    phase_id = uuid4()
    assay_id = uuid4()
    with Session(engine) as db:
        db.add_all(
            [
                ProcessPhase(
                    id=phase_id,
                    run_id=ids["run_a"],
                    phase_type="production",
                    start_event_id=ids["event_a"],
                    end_event_id=ids["event_a"],
                ),
                AssayResult(
                    id=assay_id,
                    sample_id=ids["sample_a"],
                    run_id=ids["run_a"],
                    data_source_id=ids["source_a"],
                    measurement_type_id=ids["measurement_type"],
                    value_numeric=1,
                ),
            ]
        )
        db.commit()

    cases = (
        (
            "UPDATE runs SET workspace_id = :value WHERE id = :id",
            ids["run_a"],
            ids["workspace_b"],
        ),
        (
            "UPDATE data_sources SET run_id = :value WHERE id = :id",
            ids["source_a"],
            ids["run_a2"],
        ),
        (
            "UPDATE analysis_runs SET run_id = :value WHERE id = :id",
            ids["analysis_a"],
            ids["run_a2"],
        ),
        (
            """
            UPDATE analysis_results
            SET analysis_run_id = :value
            WHERE id = :id
            """,
            ids["result_a"],
            ids["analysis_a2"],
        ),
        (
            "UPDATE run_events SET run_id = :value WHERE id = :id",
            ids["event_a"],
            ids["run_a2"],
        ),
        (
            """
            UPDATE metric_mappings
            SET data_source_id = :value
            WHERE id = :id
            """,
            ids["mapping_a"],
            ids["source_a2"],
        ),
        (
            "UPDATE samples SET run_id = :value WHERE id = :id",
            ids["sample_a"],
            ids["run_a2"],
        ),
        (
            """
            UPDATE process_phases
            SET run_id = :value,
                start_event_id = :event_id,
                end_event_id = :event_id
            WHERE id = :id
            """,
            phase_id,
            ids["run_b"],
        ),
        (
            """
            UPDATE assay_results
            SET sample_id = :sample_id,
                run_id = :value,
                data_source_id = :source_id
            WHERE id = :id
            """,
            assay_id,
            ids["run_b"],
        ),
    )
    for statement, row_id, value in cases:
        _reject(
            engine,
            statement,
            {
                "id": row_id,
                "value": value,
                "analysis_id": ids["analysis_b"],
                "result_id": ids["result_b"],
                "event_id": ids["event_b"],
                "sample_id": ids["sample_b"],
                "source_id": ids["source_b"],
            },
            sqlstate="23514",
        )
    engine.dispose()


@pytest.mark.integration
def test_composite_links_preserve_locked_delete_semantics(guarded_database):
    engine = create_engine(guarded_database.migration_database_url)
    ids = _seed_workspace_graph(engine)
    reversal_id = uuid4()
    with engine.begin() as connection:
        _insert(
            connection,
            """
            INSERT INTO curation_actions (
                id, workspace_id, action_type, actor, reversed_action_id
            )
            VALUES (:id, :workspace_id, 'reverse_action', 'test', :action_id)
            """,
            id=reversal_id,
            workspace_id=ids["workspace_a"],
            action_id=ids["curation_a"],
        )
        connection.execute(
            text("DELETE FROM experiments WHERE id = :id"),
            {"id": ids["experiment_a"]},
        )
        connection.execute(
            text("DELETE FROM uploaded_files WHERE id = :id"),
            {"id": ids["file_a"]},
        )
        connection.execute(
            text("DELETE FROM runs WHERE id = :id"),
            {"id": ids["run_a2"]},
        )
        connection.execute(
            text("DELETE FROM curation_actions WHERE id = :id"),
            {"id": ids["curation_a"]},
        )

        run_links = connection.execute(
            text(
                """
                SELECT experiment_id, workspace_id
                FROM runs WHERE id = :id
                """
            ),
            {"id": ids["run_a"]},
        ).one()
        source_links = connection.execute(
            text(
                """
                SELECT uploaded_file_id, workspace_id
                FROM data_sources WHERE id = :id
                """
            ),
            {"id": ids["source_a"]},
        ).one()
        analysis_links = connection.execute(
            text(
                """
                SELECT run_id, workspace_id
                FROM analysis_runs WHERE id IN (:analysis_a, :analysis_a2)
                ORDER BY id
                """
            ),
            {
                "analysis_a": ids["analysis_a"],
                "analysis_a2": ids["analysis_a2"],
            },
        ).all()
        reversal_links = connection.execute(
            text(
                """
                SELECT reversed_action_id, reversed_by_action_id, workspace_id
                FROM curation_actions WHERE id = :id
                """
            ),
            {"id": reversal_id},
        ).one()

    assert run_links == (None, ids["workspace_a"])
    assert source_links == (None, ids["workspace_a"])
    assert all(run_id is None or run_id == ids["run_a"] for run_id, _ in analysis_links)
    assert all(workspace_id == ids["workspace_a"] for _, workspace_id in analysis_links)
    assert reversal_links == (None, None, ids["workspace_a"])
    engine.dispose()


@pytest.mark.integration
def test_ingestion_rows_preserve_source_lineage(guarded_database):
    engine = create_engine(guarded_database.migration_database_url)
    ids = _seed_workspace_graph(engine)
    _reject(
        engine,
        """
        INSERT INTO measurement_channels (
            workspace_id, run_id, data_source_id, ingestion_job_id,
            acquisition_id, acquisition_source_segment_id, measurement_type_id,
            chunk_no, column_name, unit_resolution, point_count,
            first_time_hours, last_time_hours,
            row_index, time_hours, value
        )
        VALUES (
            :workspace_id, :run_id, :source_id, :job_id,
            :acquisition_id, :segment_id, :metric_id,
            1, 'invalid', 'absent', 1,
            0.0, 0.0,
            ARRAY[1]::integer[], ARRAY[0.0]::double precision[],
            ARRAY[1.0]::double precision[]
        )
        """,
        {
            "workspace_id": ids["workspace_a"],
            "run_id": ids["run_a"],
            "source_id": ids["source_b"],
            "job_id": ids["job_a"],
            "acquisition_id": ids["acquisition_a"],
            "segment_id": ids["segment_a"],
            "metric_id": ids["measurement_type"],
        },
        sqlstate="23503",
    )
    _reject(
        engine,
        """
        UPDATE ingestion_jobs
        SET data_source_id = :source_id
        WHERE id = :job_id
        """,
        {"job_id": ids["job_a"], "source_id": ids["source_b"]},
        sqlstate="23514",
    )
    _reject(
        engine,
        """
        INSERT INTO measurement_channels (
            workspace_id, run_id, data_source_id, ingestion_job_id,
            acquisition_id, acquisition_source_segment_id, measurement_type_id,
            metric_mapping_id, chunk_no,
            column_name, unit_resolution, point_count,
            first_time_hours, last_time_hours,
            row_index, time_hours, value
        )
        VALUES (
            :workspace_id, :run_id, :source_id, :job_id,
            :acquisition_id, :segment_id, :metric_id,
            :mapping_id, 1,
            'value-a', 'absent', 1,
            0.0, 0.0,
            ARRAY[1]::integer[], ARRAY[0.0]::double precision[],
            ARRAY[1.0]::double precision[]
        )
        """,
        {
            "workspace_id": ids["workspace_a"],
            "run_id": ids["run_a"],
            "source_id": ids["source_a"],
            "job_id": ids["job_a"],
            "acquisition_id": ids["acquisition_a"],
            "segment_id": ids["segment_a"],
            "metric_id": ids["measurement_type"],
            "mapping_id": ids["mapping_b"],
        },
        sqlstate="23503",
    )
    engine.dispose()


@pytest.mark.integration
def test_measurement_insert_pins_its_parent_without_blocking_progress(guarded_database):
    engine = create_engine(guarded_database.migration_database_url)
    ids = _seed_workspace_graph(engine)
    with engine.connect() as inserting, engine.connect() as mutating:
        inserting.begin()
        mutating.begin()
        _insert(
            inserting,
            """
            INSERT INTO measurement_channels (
                workspace_id, run_id, data_source_id, ingestion_job_id,
                acquisition_id, acquisition_source_segment_id, measurement_type_id,
                chunk_no, column_name, unit_resolution, point_count,
                first_time_hours, last_time_hours,
                row_index, time_hours, value
            )
            VALUES (
                :workspace_id, :run_id, :source_id, :job_id,
                :acquisition_id, :segment_id, :metric_id,
                1, 'parent-lock', 'absent', 1,
                0.0, 0.0,
                ARRAY[60]::integer[], ARRAY[0.0]::double precision[],
                ARRAY[1.0]::double precision[]
            )
            """,
            workspace_id=ids["workspace_a"],
            run_id=ids["run_a"],
            source_id=ids["source_a"],
            job_id=ids["job_a"],
            acquisition_id=ids["acquisition_a"],
            segment_id=ids["segment_a"],
            metric_id=ids["measurement_type"],
        )
        # lock_timeout rather than a sleep: the trigger's key-share lock is held
        # until `inserting` ends, so a blocked statement can only finish by timing
        # out, and the test must not wait for the default (none).
        mutating.execute(text("SET LOCAL lock_timeout = '250ms'"))

        with pytest.raises(DBAPIError) as exc_info:
            mutating.execute(
                text("DELETE FROM ingestion_jobs WHERE id = :job_id"),
                {"job_id": ids["job_a"]},
            )
        assert exc_info.value.orig.sqlstate == "55P03", (
            "an uncommitted lineage insert did not pin its parent ingestion_jobs row: "
            f"the competing DELETE ended with {exc_info.value.orig.sqlstate} instead of "
            "waiting for the lock and timing out (55P03)"
        )
        mutating.rollback()
        mutating.begin()
        mutating.execute(text("SET LOCAL lock_timeout = '250ms'"))

        with pytest.raises(DBAPIError) as exc_info:
            mutating.execute(
                text(
                    """
                    UPDATE ingestion_jobs
                    SET data_source_id = :source_id
                    WHERE id = :job_id
                    """
                ),
                {"source_id": ids["source_b"], "job_id": ids["job_a"]},
            )
        assert exc_info.value.orig.sqlstate == "55P03", (
            "the job/source foreign-key identity must remain pinned while its lineage "
            f"insert is open: the UPDATE ended with {exc_info.value.orig.sqlstate}"
        )
        mutating.rollback()
        mutating.begin()
        mutating.execute(text("SET LOCAL lock_timeout = '250ms'"))

        progress = mutating.execute(
            text("UPDATE ingestion_jobs SET current_step = 'parse' WHERE id = :job_id"),
            {"job_id": ids["job_a"]},
        ).rowcount
        assert progress == 1, (
            "a separate session must be able to commit lease and progress writes while "
            "the scientific transaction is still inserting lineage rows (#639)"
        )
        mutating.rollback()
        inserting.commit()

        with pytest.raises(DBAPIError) as exc_info:
            mutating.execute(
                text("UPDATE ingestion_jobs SET data_source_id = :source_id WHERE id = :job_id"),
                {"source_id": ids["source_b"], "job_id": ids["job_a"]},
            )
        assert exc_info.value.orig.sqlstate == "23514", (
            "the immutable-source trigger must refuse reassignment after the lineage "
            "transaction releases its parent lock"
        )
        mutating.rollback()
    engine.dispose()


@pytest.mark.integration
def test_temp_tables_cannot_shadow_workspace_trigger_lookups(
    guarded_database,
):
    migration_url = guarded_database.migration_database_url
    engine = create_engine(migration_url)
    ids = _seed_workspace_graph(engine)
    role_name = f"fermplot_test_shadow_{uuid4().hex[:12]}"
    password = f"pw-{uuid4().hex}"
    app_url = _psycopg_url(
        migration_url,
        username=role_name,
        password=password,
    )
    ensure_app_role(app_dsn=app_url, migration_dsn=migration_url)
    shadowed = uuid4()

    try:
        with psycopg.connect(app_url, autocommit=True) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO public.analysis_runs (
                        id, workspace_id, run_id, analysis_type, method_version
                    )
                    VALUES (%s, %s, %s, 'temp-shadow', 'v1')
                    """,
                    (shadowed, ids["workspace_a"], ids["run_a"]),
                )
                cursor.execute("CREATE TEMP TABLE runs (id uuid PRIMARY KEY)")
                with pytest.raises(psycopg.Error) as exc_info:
                    cursor.execute(
                        "UPDATE public.analysis_runs SET run_id = NULL WHERE id = %s",
                        (shadowed,),
                    )
                assert exc_info.value.sqlstate == "23514"
    finally:
        owner_url = _psycopg_url(migration_url)
        with psycopg.connect(owner_url, autocommit=True) as connection:
            with connection.cursor() as cursor:
                cursor.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role_name)))
                cursor.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role_name)))
        engine.dispose()


@pytest.mark.integration
def test_samples_and_assays_follow_run_lineage(guarded_database):
    engine = create_engine(guarded_database.migration_database_url)
    ids = _seed_workspace_graph(engine)
    with engine.begin() as connection:
        _insert(
            connection,
            """
            INSERT INTO assay_results (
                sample_id, run_id, data_source_id, measurement_type_id,
                value_numeric
            )
            VALUES (
                :sample_id, :run_id, :source_id, :measurement_type, 1
            )
            """,
            sample_id=ids["sample_a"],
            run_id=ids["run_a"],
            source_id=ids["source_a"],
            measurement_type=ids["measurement_type"],
        )

    sample_statement = """
        INSERT INTO samples (
            run_id, data_source_id, sample_code, run_event_id
        )
        VALUES (:run_id, :source_id, :sample_code, :event_id)
    """
    for source_id, event_id, code in (
        (ids["source_b"], None, "cross-source"),
        (None, ids["event_b"], "cross-event"),
    ):
        _reject(
            engine,
            sample_statement,
            {
                "run_id": ids["run_a"],
                "source_id": source_id,
                "sample_code": code,
                "event_id": event_id,
            },
            sqlstate="23514",
        )

    assay_statement = """
        INSERT INTO assay_results (
            sample_id, run_id, data_source_id, measurement_type_id,
            value_numeric
        )
        VALUES (
            :sample_id, :run_id, :source_id, :measurement_type, 2
        )
    """
    for sample_id, source_id in (
        (ids["sample_b"], None),
        (ids["sample_a"], ids["source_b"]),
    ):
        _reject(
            engine,
            assay_statement,
            {
                "sample_id": sample_id,
                "run_id": ids["run_a"],
                "source_id": source_id,
                "measurement_type": ids["measurement_type"],
            },
            sqlstate="23514",
        )
    engine.dispose()
