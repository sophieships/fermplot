"""Database-level coverage for workspace and lineage isolation."""

from __future__ import annotations

from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from threading import Barrier
from uuid import UUID, uuid4

import pytest
import psycopg
from psycopg import sql
from sqlalchemy import Engine, create_engine, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.db.app_role import ensure_app_role
from app.db.bulk import insert_models_in_batches
from app.models.domain import (
    AnalysisResult, AnalysisRun, AssayResult, CurationAction, DataSource, DerivedMetric, Experiment, IngestionJob,
    Measurement, MeasurementNormalized, MeasurementRaw, MeasurementType, MetricMapping,
    ProcessPhase, Run, RunEvent, RunMetric, Sample, UploadedFile, Workspace,
)

from app.services.acquisitions import ensure_source_segment
from app.services.audit_context import AuditContext
from app.services.ingestion_pipeline import IngestionPipeline
from tests.migration_fixtures import _psycopg_url

pytestmark = pytest.mark.core

def _insert(connection, statement: str, **parameters) -> None:
    connection.execute(text(statement), parameters)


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


_NORMALIZED_INSERT = """
    INSERT INTO measurements_normalized (
        id, raw_measurement_id, job_id, data_source_id,
        measurement_type_id, metric_mapping_id, time_hours, value_condition
    )
    VALUES (
        :id, :raw_id, :job_id, :source_id,
        :measurement_type_id, :mapping_id, :time_hours, 'blank'
    )
"""


def _reject_copy_batch(engine: Engine, rows: list, *, sqlstate: str) -> None:
    model = type(rows[0])
    table = model.__tablename__
    row_ids = [row.id for row in rows]
    with Session(engine) as session:
        with pytest.raises(psycopg.Error) as exc_info:
            insert_models_in_batches(session, rows)
        assert exc_info.value.sqlstate == sqlstate, (
            f"the {table} COPY batch failed with {exc_info.value.sqlstate}, "
            f"not the expected lineage rejection {sqlstate}"
        )
        # Read on a second connection before the rollback: only a committed row is
        # visible there, so this is what proves insert_models_in_batches commits no
        # batch of its own.
        with engine.connect() as observer:
            committed = (
                observer.execute(select(model.id).where(model.id.in_(row_ids)))
                .scalars()
                .all()
            )
        assert committed == [], (
            f"a {table} COPY batch holding one cross-lineage row committed "
            f"{len(committed)} of its {len(rows)} rows"
        )
        session.rollback()


def _seed_workspace_graph(engine: Engine) -> dict[str, UUID]:
    owners = ("workspace", "experiment", "run", "file", "source", "job", "mapping",
              "raw", "analysis", "result", "event", "measurement", "sample", "curation")
    ids = {f"{owner}_{suffix}": uuid4() for owner in owners for suffix in ("a", "b")}
    ids.update({f"{owner}_a2": uuid4() for owner in ("run", "source", "analysis", "result")})
    with Session(engine) as db:
        ids["measurement_type"] = db.scalar(select(MeasurementType.id).order_by(MeasurementType.code).limit(1))
        metric = ids["measurement_type"]
        for suffix in ("a", "b"):
            workspace, run, source = (ids[f"{owner}_{suffix}"] for owner in ("workspace", "run", "source"))
            db.add(Workspace(id=workspace, slug=f"workspace-{suffix}", name=f"Workspace {suffix.upper()}"))
            db.flush()
            db.add(Experiment(id=ids[f"experiment_{suffix}"], workspace_id=workspace, name=f"Experiment {suffix.upper()}"))
            db.add(UploadedFile(id=ids[f"file_{suffix}"], workspace_id=workspace, filename=f"{suffix}.csv", file_size=1))
            db.flush()
            db.add(Run(id=run, workspace_id=workspace, experiment_id=ids[f"experiment_{suffix}"], name=f"Run {suffix.upper()}"))
            db.flush()
            db.add(DataSource(id=source, workspace_id=workspace, run_id=run,
                              uploaded_file_id=ids[f"file_{suffix}"], source_type="csv_upload", source_name=f"source-{suffix}"))
            db.add(AnalysisRun(id=ids[f"analysis_{suffix}"], workspace_id=workspace, run_id=run,
                               uploaded_file_id=ids[f"file_{suffix}"], analysis_type="growth", method_version="v1"))
            db.add(RunEvent(id=ids[f"event_{suffix}"], run_id=run, event_type="sample"))
            db.add(Measurement(id=ids[f"measurement_{suffix}"], workspace_id=workspace,
                               run_id=run, file_id=ids[f"file_{suffix}"], measurement_type_id=metric,
                               time_hours=0, value_numeric=1))
            db.add(CurationAction(id=ids[f"curation_{suffix}"], workspace_id=workspace,
                                  action_type="mark_invalid", actor="test"))
            db.flush()
            db.add(IngestionJob(id=ids[f"job_{suffix}"], data_source_id=source))
            db.add(MetricMapping(id=ids[f"mapping_{suffix}"], data_source_id=source,
                                 column_name=f"value-{suffix}", measurement_type_id=metric, resolution_method="exact"))
            db.add(AnalysisResult(id=ids[f"result_{suffix}"], analysis_run_id=ids[f"analysis_{suffix}"],
                                  result_type="scalar", measurement_type_id=metric))
            db.add(Sample(id=ids[f"sample_{suffix}"], run_id=run, data_source_id=source,
                          sample_code=f"sample-{suffix}", run_event_id=ids[f"event_{suffix}"]))
            db.flush()
            db.add(MeasurementRaw(id=ids[f"raw_{suffix}"], job_id=ids[f"job_{suffix}"],
                                  data_source_id=source, row_index=0, column_name=f"value-{suffix}",
                                  value_condition="blank"))
        db.add(Run(id=ids["run_a2"], workspace_id=ids["workspace_a"],
                   experiment_id=ids["experiment_a"], name="Run A2"))
        db.flush()
        db.add(DataSource(id=ids["source_a2"], workspace_id=ids["workspace_a"],
                          run_id=ids["run_a2"], source_type="api_import", source_name="source-a2"))
        db.add(AnalysisRun(id=ids["analysis_a2"], workspace_id=ids["workspace_a"],
                           run_id=ids["run_a2"], analysis_type="growth", method_version="v1"))
        db.flush()
        db.add(AnalysisResult(id=ids["result_a2"], analysis_run_id=ids["analysis_a2"],
                              result_type="scalar", measurement_type_id=metric))
        db.commit()
    return ids


def _generation_rows(
    ids, *, job, source, workspace, run, count, curated_job=None, segment=None
):
    lineage = {} if segment is None else {
        "acquisition_id": segment.acquisition_id, "acquisition_source_segment_id": segment.id,
    }
    raw = [MeasurementRaw(
        id=uuid4(), job_id=job, data_source_id=source, row_index=i + 1, column_name="value",
        value_numeric=i, **lineage,
    ) for i in range(count)]
    normalized = [MeasurementNormalized(
        id=uuid4(), raw_measurement_id=row.id, job_id=job, data_source_id=source,
        measurement_type_id=ids["measurement_type"], time_hours=i, value_numeric=i,
        unit_resolution="resolved", **lineage,
    ) for i, row in enumerate(raw)]
    curated = [Measurement(
        id=uuid4(), workspace_id=workspace, run_id=run, ingestion_job_id=curated_job,
        normalized_measurement_id=row.id, measurement_type_id=ids["measurement_type"],
        time_hours=i, value_numeric=i,
    ) for i, row in enumerate(normalized)]
    return raw, normalized, curated


@pytest.mark.integration
@pytest.mark.scale
def test_curate_more_observations_than_bind_parameters(guarded_database):
    engine = create_engine(guarded_database.migration_database_url)
    ids = _seed_workspace_graph(engine)
    with Session(engine) as db:
        segment = ensure_source_segment(
            db, db.get(DataSource, ids["source_a"]), channel_key="value",
            channel_kind="parser_column", coordinate_frame="source_relative",
        )
        raw, normalized, _ = _generation_rows(
            ids, job=ids["job_a"], source=ids["source_a"], workspace=ids["workspace_a"],
            run=ids["run_a"], count=65_536, segment=segment,
        )
        insert_models_in_batches(db, raw)
        insert_models_in_batches(db, normalized)
        expected = {(row.id, row.value_numeric, ids["workspace_a"]) for row in normalized}
        IngestionPipeline(db)._step_curate(
            db.get(IngestionJob, ids["job_a"]), str(ids["run_a"]),
            "UTC", str(ids["source_a"]), ids["workspace_a"],
        )
        actual = db.execute(select(
            Measurement.normalized_measurement_id, Measurement.value_numeric,
            Measurement.workspace_id,
        ).where(Measurement.normalized_measurement_id.is_not(None))).all()
        assert set(actual) == expected


@pytest.mark.integration
@pytest.mark.scale
def test_replace_generation_with_more_prior_rows_than_bind_parameters(guarded_database):
    engine = create_engine(guarded_database.migration_database_url)
    ids = _seed_workspace_graph(engine)
    new_job = uuid4()
    with Session(engine) as db:
        previous_job = db.get(IngestionJob, ids["job_a"])
        previous_job.status = "running"
        db.flush()
        previous_job.status = "completed"
        previous_job.completed_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
        db.flush()
        db.add(IngestionJob(id=new_job, data_source_id=ids["source_a"]))
        db.flush()
        source_a = {"source": ids["source_a"], "workspace": ids["workspace_a"], "run": ids["run_a"]}
        # Older curated rows carry no generation tag, so only their normalized rows
        # tie them to this source.
        old = _generation_rows(ids, job=ids["job_a"], count=65_536, **source_a)
        new = _generation_rows(ids, job=new_job, count=2, curated_job=new_job, **source_a)
        sibling = _generation_rows(
            ids, job=ids["job_b"], source=ids["source_b"], workspace=ids["workspace_b"],
            run=ids["run_b"], count=2, curated_job=ids["job_b"],
        )
        for layer in range(3):
            for generation in (old, new, sibling):
                insert_models_in_batches(db, generation[layer])

        IngestionPipeline(db)._replace_canonical_generation(
            db.get(IngestionJob, new_job),
            db.get(DataSource, ids["source_a"]),
            AuditContext(actor_name="replacement-test", source="system"),
        )

        assert set(db.scalars(select(Measurement.id).where(
            Measurement.normalized_measurement_id.is_not(None)
        ))) == {row.id for row in new[2] + sibling[2]}
        assert set(db.scalars(select(MeasurementNormalized.id))) == {
            row.id for row in new[1] + sibling[1]
        }
        assert set(db.scalars(select(MeasurementRaw.id))) == {
            ids["raw_b"], *(row.id for row in new[0] + sibling[0]),
        }
        assert db.scalar(select(IngestionJob.status).where(IngestionJob.id == ids["job_a"])) == "superseded"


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
            INSERT INTO measurements (
                workspace_id, run_id, measurement_type_id, time_hours,
                value_numeric
            )
            VALUES (:workspace, :linked_id, :measurement_type, 1, 1)
            """,
            ids["run_b"],
        ),
        (
            """
            INSERT INTO measurements (
                workspace_id, file_id, measurement_type_id, time_hours,
                value_numeric
            )
            VALUES (:workspace, :linked_id, :measurement_type, 1, 1)
            """,
            ids["file_b"],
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
            INSERT INTO analysis_runs (
                workspace_id, uploaded_file_id, analysis_type, method_version
            )
            VALUES (:workspace, :linked_id, 'growth', 'invalid-file')
            """,
            ids["file_b"],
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
            INSERT INTO measurements (
                workspace_id, measurement_type_id, time_hours, value_numeric
            )
            VALUES (:workspace_id, :measurement_type_id, 2, 3)
            """,
            workspace_id=ids["workspace_a"],
            measurement_type_id=ids["measurement_type"],
        )
        count = connection.execute(
            text(
                """
                SELECT count(*) FROM measurements
                WHERE workspace_id = :workspace_id
                """
            ),
            {"workspace_id": ids["workspace_a"]},
        ).scalar_one()
        assert count == 2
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
def test_derived_metrics_and_phase_events_follow_run_lineage(guarded_database):
    engine = create_engine(guarded_database.migration_database_url)
    ids = _seed_workspace_graph(engine)
    valid_metric_id = uuid4()
    derived_statement = """
        INSERT INTO derived_metrics (
            id, run_id, analysis_run_id, analysis_result_id, result_type,
            method_version, version, lineage_hash
        )
        VALUES (
            :id, :run_id, :analysis_id, :result_id, :result_type,
            'v1', 1, :lineage_hash
        )
    """
    with engine.begin() as connection:
        connection.execute(
            text(derived_statement),
            {
                "id": valid_metric_id,
                "run_id": ids["run_a"],
                "analysis_id": ids["analysis_a"],
                "result_id": ids["result_a"],
                "result_type": "valid",
                "lineage_hash": "valid",
            },
        )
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

    for analysis_id, result_id, result_type in (
        (ids["analysis_a2"], None, "same-workspace-analysis"),
        (None, ids["result_a2"], "same-workspace-result"),
        (
            ids["analysis_a"],
            ids["result_a2"],
            "same-workspace-result-analysis-disagree",
        ),
        (ids["analysis_b"], None, "cross-analysis"),
        (None, ids["result_b"], "cross-result"),
        (ids["analysis_a"], ids["result_b"], "result-analysis-disagree"),
    ):
        _reject(
            engine,
            derived_statement,
            {
                "id": uuid4(),
                "run_id": ids["run_a"],
                "analysis_id": analysis_id,
                "result_id": result_id,
                "result_type": result_type,
                "lineage_hash": result_type,
            },
            sqlstate="23514",
        )

    _reject(
        engine,
        """
        UPDATE derived_metrics
        SET analysis_run_id = :analysis_id, analysis_result_id = NULL
        WHERE id = :metric_id
        """,
        {
            "analysis_id": ids["analysis_a2"],
            "metric_id": valid_metric_id,
        },
        sqlstate="23514",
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
    normalized_id = uuid4()
    second_raw_id = uuid4()
    initially_unlinked_measurement_id = uuid4()
    initially_unmapped_normalized_id = uuid4()
    derived_id = uuid4()
    phase_id = uuid4()
    assay_id = uuid4()
    run_metric_id = uuid4()
    with Session(engine) as db:
        db.add(MeasurementRaw(id=second_raw_id, job_id=ids["job_a"],
                              data_source_id=ids["source_a"], row_index=1, column_name="value-a",
                              value_condition="blank"))
        db.flush()
        normalized = MeasurementNormalized(
            id=normalized_id, raw_measurement_id=second_raw_id, job_id=ids["job_a"],
            data_source_id=ids["source_a"], measurement_type_id=ids["measurement_type"],
            metric_mapping_id=ids["mapping_a"], time_hours=0, value_condition="blank",
        )
        unmapped = MeasurementNormalized(
            id=initially_unmapped_normalized_id, raw_measurement_id=ids["raw_a"],
            job_id=ids["job_a"], data_source_id=ids["source_a"],
            measurement_type_id=ids["measurement_type"], time_hours=1, value_condition="blank",
        )
        unlinked = Measurement(
            id=initially_unlinked_measurement_id, workspace_id=ids["workspace_a"],
            measurement_type_id=ids["measurement_type"], time_hours=1, value_numeric=1,
        )
        db.add_all([normalized, unmapped, unlinked])
        db.flush()
        unlinked.run_id = ids["run_a"]
        unmapped.metric_mapping_id = ids["mapping_a"]
        db.add_all([
            DerivedMetric(id=derived_id, run_id=ids["run_a"], analysis_run_id=ids["analysis_a"],
                          result_type="parent-update", method_version="v1", version=1, lineage_hash="parent-update"),
            ProcessPhase(id=phase_id, run_id=ids["run_a"], phase_type="production",
                         start_event_id=ids["event_a"], end_event_id=ids["event_a"]),
            AssayResult(id=assay_id, sample_id=ids["sample_a"], run_id=ids["run_a"],
                        data_source_id=ids["source_a"], measurement_type_id=ids["measurement_type"],
                        measurement_id=ids["measurement_a"], value_numeric=1),
            RunMetric(id=run_metric_id, run_id=ids["run_a"], measurement_type_id=ids["measurement_type"], value_numeric=1),
        ])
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
            """
            UPDATE measurements_raw
            SET data_source_id = :value
            WHERE id = :id
            """,
            ids["raw_a"],
            ids["source_a2"],
        ),
        (
            """
            UPDATE measurements_normalized
            SET data_source_id = :value
            WHERE id = :id
            """,
            normalized_id,
            ids["source_a2"],
        ),
        (
            "UPDATE measurements SET run_id = :value WHERE id = :id",
            initially_unlinked_measurement_id,
            ids["run_a2"],
        ),
        (
            "UPDATE samples SET run_id = :value WHERE id = :id",
            ids["sample_a"],
            ids["run_a2"],
        ),
        (
            """
            UPDATE derived_metrics
            SET run_id = :value,
                analysis_run_id = :analysis_id,
                analysis_result_id = :result_id
            WHERE id = :id
            """,
            derived_id,
            ids["run_b"],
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
                data_source_id = :source_id,
                measurement_id = :measurement_id
            WHERE id = :id
            """,
            assay_id,
            ids["run_b"],
        ),
        (
            "UPDATE run_metrics SET run_id = :value WHERE id = :id",
            run_metric_id,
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
                "measurement_id": ids["measurement_b"],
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
            text(
                """
                UPDATE measurements
                SET file_id = NULL
                WHERE workspace_id = :workspace_id
                """
            ),
            {"workspace_id": ids["workspace_a"]},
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
                SELECT run_id, uploaded_file_id, workspace_id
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
    assert all(
        run_id is None or run_id == ids["run_a"]
        for run_id, _, _ in analysis_links
    )
    assert all(file_id is None for _, file_id, _ in analysis_links)
    assert all(
        workspace_id == ids["workspace_a"]
        for _, _, workspace_id in analysis_links
    )
    assert reversal_links == (None, None, ids["workspace_a"])
    engine.dispose()


@pytest.mark.integration
def test_ingestion_rows_preserve_source_lineage(guarded_database):
    engine = create_engine(guarded_database.migration_database_url)
    ids = _seed_workspace_graph(engine)
    _reject(
        engine,
        """
        INSERT INTO measurements_raw (
            job_id, data_source_id, row_index, column_name, value_condition
        )
        VALUES (:job_id, :source_id, 1, 'invalid', 'blank')
        """,
        {"job_id": ids["job_a"], "source_id": ids["source_b"]},
        sqlstate="23514",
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

    normalized_statement = """
        INSERT INTO measurements_normalized (
            id, raw_measurement_id, job_id, data_source_id,
            measurement_type_id, metric_mapping_id, time_hours, value_condition
        )
        VALUES (
            :id, :raw_id, :job_id, :source_id, :measurement_type,
            :mapping_id, 0, 'blank'
        )
    """
    normalized_a = uuid4()
    normalized_b = uuid4()
    unused_raw_a = (uuid4(), uuid4())
    with engine.begin() as connection:
        connection.execute(
            text(normalized_statement),
            {
                "id": normalized_a,
                "raw_id": ids["raw_a"],
                "job_id": ids["job_a"],
                "source_id": ids["source_a"],
                "measurement_type": ids["measurement_type"],
                "mapping_id": ids["mapping_a"],
            },
        )
        for row_index, raw_id in enumerate(unused_raw_a, start=1):
            connection.execute(
                text(
                    """
                    INSERT INTO measurements_raw (
                        id, job_id, data_source_id, row_index, column_name, value_condition
                    )
                    VALUES (:id, :job_id, :source_id, :row_index, 'value-a', 'blank')
                    """
                ),
                {
                    "id": raw_id,
                    "job_id": ids["job_a"],
                    "source_id": ids["source_a"],
                    "row_index": row_index,
                },
            )
        connection.execute(
            text(normalized_statement),
            {
                "id": normalized_b,
                "raw_id": ids["raw_b"],
                "job_id": ids["job_b"],
                "source_id": ids["source_b"],
                "measurement_type": ids["measurement_type"],
                "mapping_id": ids["mapping_b"],
            },
        )

    for raw_id, job_id, source_id, mapping_id in (
        (
            ids["raw_b"],
            ids["job_a"],
            ids["source_a"],
            ids["mapping_a"],
        ),
        (
            ids["raw_a"],
            ids["job_b"],
            ids["source_a"],
            ids["mapping_a"],
        ),
        (
                unused_raw_a[0],
                ids["job_a"],
                ids["source_b"],
                ids["mapping_b"],
            ),
            (
                unused_raw_a[1],
            ids["job_a"],
            ids["source_a"],
            ids["mapping_b"],
        ),
    ):
        _reject(
            engine,
            normalized_statement,
            {
                "id": uuid4(),
                "raw_id": raw_id,
                "job_id": job_id,
                "source_id": source_id,
                "measurement_type": ids["measurement_type"],
                "mapping_id": mapping_id,
            },
            sqlstate="23514",
        )

    with engine.begin() as connection:
        _insert(
            connection,
            """
            INSERT INTO measurements (
                workspace_id, run_id, normalized_measurement_id,
                measurement_type_id, time_hours, value_numeric
            )
            VALUES (
                :workspace_id, :run_id, :normalized_id,
                :measurement_type_id, 1, 1
            )
            """,
            workspace_id=ids["workspace_a"],
            run_id=ids["run_a"],
            normalized_id=normalized_a,
            measurement_type_id=ids["measurement_type"],
        )
    _reject(
        engine,
        """
        INSERT INTO measurements (
            workspace_id, run_id, normalized_measurement_id,
            measurement_type_id, time_hours, value_numeric
        )
        VALUES (
            :workspace_id, :run_id, :normalized_id,
            :measurement_type_id, 1, 1
        )
        """,
        {
            "workspace_id": ids["workspace_a"],
            "run_id": ids["run_a"],
            "normalized_id": normalized_b,
            "measurement_type_id": ids["measurement_type"],
        },
        sqlstate="23514",
    )
    _reject(
        engine,
        """
        UPDATE measurements_normalized
        SET metric_mapping_id = NULL
        WHERE id = :normalized_id
        """,
        {"normalized_id": normalized_a},
        sqlstate="23514",
    )
    with engine.begin() as connection:
        connection.execute(
            text("DELETE FROM metric_mappings WHERE id = :mapping_id"),
            {"mapping_id": ids["mapping_a"]},
        )
        assert connection.execute(
            text(
                """
                SELECT metric_mapping_id
                FROM measurements_normalized
                WHERE id = :normalized_id
                """
            ),
            {"normalized_id": normalized_a},
        ).scalar_one_or_none() is None
    engine.dispose()


@pytest.mark.integration
def test_measurement_lineage_copy_rejects_a_mixed_batch_atomically(guarded_database):
    engine = create_engine(guarded_database.migration_database_url)
    ids = _seed_workspace_graph(engine)
    normalized_a = uuid4()
    normalized_b = uuid4()
    batch_raw_a = uuid4()
    with engine.begin() as connection:
        _insert(
            connection,
            """
            INSERT INTO measurements_raw (
                id, job_id, data_source_id, row_index, column_name, value_condition
            )
            VALUES (:id, :job_id, :source_id, 40, 'copy-batch', 'blank')
            """,
            id=batch_raw_a,
            job_id=ids["job_a"],
            source_id=ids["source_a"],
        )
        for normalized_id, suffix in ((normalized_a, "a"), (normalized_b, "b")):
            _insert(
                connection,
                _NORMALIZED_INSERT,
                id=normalized_id,
                raw_id=ids[f"raw_{suffix}"],
                job_id=ids[f"job_{suffix}"],
                source_id=ids[f"source_{suffix}"],
                measurement_type_id=ids["measurement_type"],
                mapping_id=ids[f"mapping_{suffix}"],
                time_hours=0,
            )

    _reject_copy_batch(
        engine,
        [
            MeasurementRaw(
                id=uuid4(),
                job_id=ids["job_a"],
                data_source_id=source_id,
                row_index=row_index,
                column_name="copy-atomic",
                value_condition="blank",
            )
            for row_index, source_id in (
                (41, ids["source_a"]),
                (42, ids["source_b"]),
            )
        ],
        sqlstate="23514",
    )
    _reject_copy_batch(
        engine,
        [
            MeasurementNormalized(
                id=uuid4(),
                raw_measurement_id=batch_raw_a,
                job_id=ids["job_a"],
                data_source_id=ids["source_a"],
                measurement_type_id=ids["measurement_type"],
                metric_mapping_id=ids["mapping_a"],
                time_hours=41.0,
                value_condition="blank",
            ),
            MeasurementNormalized(
                id=uuid4(),
                raw_measurement_id=ids["raw_b"],
                job_id=ids["job_a"],
                data_source_id=ids["source_a"],
                measurement_type_id=ids["measurement_type"],
                metric_mapping_id=ids["mapping_a"],
                time_hours=42.0,
                value_condition="blank",
            ),
        ],
        sqlstate="23514",
    )
    _reject_copy_batch(
        engine,
        [
            Measurement(
                id=uuid4(),
                workspace_id=ids["workspace_a"],
                run_id=ids["run_a"],
                normalized_measurement_id=normalized_id,
                measurement_type_id=ids["measurement_type"],
                time_hours=time_hours,
                value_numeric=1.0,
            )
            for normalized_id, time_hours in (
                (normalized_a, 41.0),
                (normalized_b, 42.0),
            )
        ],
        sqlstate="23514",
    )
    engine.dispose()


@pytest.mark.integration
def test_curated_lineage_check_holds_until_the_end_of_a_deferring_transaction(
    guarded_database,
):
    engine = create_engine(guarded_database.migration_database_url)
    ids = _seed_workspace_graph(engine)
    measurement_id = uuid4()
    normalized_a = uuid4()
    normalized_b = uuid4()
    with engine.begin() as connection:
        for normalized_id, suffix in ((normalized_a, "a"), (normalized_b, "b")):
            _insert(
                connection,
                _NORMALIZED_INSERT,
                id=normalized_id,
                raw_id=ids[f"raw_{suffix}"],
                job_id=ids[f"job_{suffix}"],
                source_id=ids[f"source_{suffix}"],
                measurement_type_id=ids["measurement_type"],
                mapping_id=ids[f"mapping_{suffix}"],
                time_hours=50,
            )
        _insert(
            connection,
            """
            INSERT INTO measurements (
                id, workspace_id, run_id, normalized_measurement_id,
                measurement_type_id, time_hours, value_numeric
            )
            VALUES (
                :id, :workspace_id, :run_id, :normalized_id,
                :measurement_type_id, 50, 1
            )
            """,
            id=measurement_id,
            workspace_id=ids["workspace_a"],
            run_id=ids["run_a"],
            normalized_id=normalized_a,
            measurement_type_id=ids["measurement_type"],
        )

    with engine.connect() as connection:
        connection.begin()
        connection.execute(
            text("SET CONSTRAINTS trg_measurements_curated_lineage DEFERRED")
        )
        connection.execute(
            text(
                """
                UPDATE measurements
                SET normalized_measurement_id = :normalized_id
                WHERE id = :id
                """
            ),
            {"normalized_id": normalized_b, "id": measurement_id},
        )
        with pytest.raises(IntegrityError) as exc_info:
            connection.execute(
                text("SET CONSTRAINTS trg_measurements_curated_lineage IMMEDIATE")
            )
        assert exc_info.value.orig.sqlstate == "23514", (
            "deferring trg_measurements_curated_lineage let a cross-workspace link "
            f"survive: SET CONSTRAINTS IMMEDIATE raised {exc_info.value.orig.sqlstate}, "
            "not the lineage check violation 23514"
        )

    with engine.connect() as connection:
        linked = connection.execute(
            text("SELECT normalized_measurement_id FROM measurements WHERE id = :id"),
            {"id": measurement_id},
        ).scalar_one()
    assert linked == normalized_a, (
        f"the rolled-back deferred update left measurement {measurement_id} linked to "
        f"{linked} instead of its own workspace's normalized row {normalized_a}"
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
            INSERT INTO measurements_raw (
                job_id, data_source_id, row_index, column_name, value_condition
            )
            VALUES (:job_id, :source_id, 60, 'parent-lock', 'blank')
            """,
            job_id=ids["job_a"],
            source_id=ids["source_a"],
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
def test_concurrent_ingestion_rejects_competing_source_mutation(
    guarded_database,
):
    engine = create_engine(guarded_database.migration_database_url)
    ids = _seed_workspace_graph(engine)
    barrier = Barrier(2, timeout=5)

    def insert_retry() -> str:
        barrier.wait()
        with engine.begin() as connection:
            _insert(
                connection,
                """
                INSERT INTO measurements_raw (
                    job_id, data_source_id, row_index, column_name, value_condition
                )
                VALUES (:job_id, :source_id, 10, 'retry', 'blank')
                """,
                job_id=ids["job_a"],
                source_id=ids["source_a"],
            )
        return "inserted"

    def mutate_source() -> str:
        barrier.wait()
        try:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        """
                        UPDATE ingestion_jobs
                        SET data_source_id = :source_id
                        WHERE id = :job_id
                        """
                    ),
                    {
                        "source_id": ids["source_b"],
                        "job_id": ids["job_a"],
                    },
                )
        except IntegrityError as error:
            assert error.orig.sqlstate == "23514"
            return "rejected"
        return "mutated"

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = (
            executor.submit(insert_retry),
            executor.submit(mutate_source),
        )
        outcomes = {future.result(timeout=10) for future in futures}

    with engine.connect() as connection:
        retry_sources = connection.execute(
            text(
                """
                SELECT count(DISTINCT data_source_id), count(*)
                FROM measurements_raw
                WHERE job_id = :job_id AND column_name = 'retry'
                """
            ),
            {"job_id": ids["job_a"]},
        ).one()
    assert outcomes == {"inserted", "rejected"}
    assert retry_sources == (1, 1)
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

    try:
        with psycopg.connect(app_url, autocommit=True) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    CREATE TEMP TABLE runs (
                        id uuid PRIMARY KEY,
                        workspace_id uuid
                    )
                    """
                )
                cursor.execute(
                    """
                    CREATE TEMP TABLE analysis_runs (
                        id uuid PRIMARY KEY,
                        run_id uuid,
                        workspace_id uuid
                    )
                    """
                )
                cursor.execute(
                    """
                    INSERT INTO runs (id, workspace_id) VALUES (%s, %s)
                    """,
                    (ids["run_a"], ids["workspace_a"]),
                )
                cursor.execute(
                    """
                    INSERT INTO analysis_runs (
                        id, run_id, workspace_id
                    )
                    VALUES (%s, %s, %s)
                    """,
                    (
                        ids["analysis_b"],
                        ids["run_a"],
                        ids["workspace_a"],
                    ),
                )
                with pytest.raises(psycopg.Error) as exc_info:
                    cursor.execute(
                        """
                        INSERT INTO public.derived_metrics (
                            run_id, analysis_run_id, result_type,
                            method_version, version, lineage_hash
                        )
                        VALUES (%s, %s, 'temp-shadow', 'v1', 1, %s)
                        """,
                        (
                            ids["run_a"],
                            ids["analysis_b"],
                            f"temp-shadow-{uuid4().hex}",
                        ),
                    )
                assert exc_info.value.sqlstate == "23514"
    finally:
        owner_url = _psycopg_url(migration_url)
        with psycopg.connect(owner_url, autocommit=True) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    sql.SQL("DROP OWNED BY {}").format(
                        sql.Identifier(role_name)
                    )
                )
                cursor.execute(
                    sql.SQL("DROP ROLE IF EXISTS {}").format(
                        sql.Identifier(role_name)
                    )
                )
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
                measurement_id, value_numeric
            )
            VALUES (
                :sample_id, :run_id, :source_id, :measurement_type,
                :measurement_id, 1
            )
            """,
            sample_id=ids["sample_a"],
            run_id=ids["run_a"],
            source_id=ids["source_a"],
            measurement_type=ids["measurement_type"],
            measurement_id=ids["measurement_a"],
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
            measurement_id, value_numeric
        )
        VALUES (
            :sample_id, :run_id, :source_id, :measurement_type,
            :measurement_id, 2
        )
    """
    for sample_id, source_id, measurement_id in (
        (ids["sample_b"], None, None),
        (ids["sample_a"], ids["source_b"], None),
        (ids["sample_a"], None, ids["measurement_b"]),
    ):
        _reject(
            engine,
            assay_statement,
            {
                "sample_id": sample_id,
                "run_id": ids["run_a"],
                "source_id": source_id,
                "measurement_type": ids["measurement_type"],
                "measurement_id": measurement_id,
            },
            sqlstate="23514",
        )
    engine.dispose()
