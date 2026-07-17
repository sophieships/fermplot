"""Database-level coverage for workspace and lineage isolation."""

from __future__ import annotations

from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import IntegrityError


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


def _seed_workspace_graph(engine: Engine) -> dict[str, UUID]:
    ids = {
        name: uuid4()
        for name in (
            "workspace_a",
            "workspace_b",
            "experiment_a",
            "experiment_b",
            "run_a",
            "run_b",
            "file_a",
            "file_b",
            "source_a",
            "source_b",
            "job_a",
            "job_b",
            "mapping_a",
            "mapping_b",
            "raw_a",
            "raw_b",
            "analysis_a",
            "analysis_b",
            "result_a",
            "result_b",
            "event_a",
            "event_b",
            "measurement_a",
            "measurement_b",
            "sample_a",
            "sample_b",
            "curation_a",
            "curation_b",
        )
    }
    with engine.begin() as connection:
        ids["measurement_type"] = connection.execute(
            text("SELECT id FROM measurement_types ORDER BY code LIMIT 1")
        ).scalar_one()
        for suffix in ("a", "b"):
            workspace_id = ids[f"workspace_{suffix}"]
            _insert(
                connection,
                """
                INSERT INTO workspaces (id, slug, name)
                VALUES (:id, :slug, :name)
                """,
                id=workspace_id,
                slug=f"workspace-{suffix}",
                name=f"Workspace {suffix.upper()}",
            )
            _insert(
                connection,
                """
                INSERT INTO experiments (id, workspace_id, name)
                VALUES (:id, :workspace_id, :name)
                """,
                id=ids[f"experiment_{suffix}"],
                workspace_id=workspace_id,
                name=f"Experiment {suffix.upper()}",
            )
            _insert(
                connection,
                """
                INSERT INTO runs (id, workspace_id, experiment_id, name)
                VALUES (:id, :workspace_id, :experiment_id, :name)
                """,
                id=ids[f"run_{suffix}"],
                workspace_id=workspace_id,
                experiment_id=ids[f"experiment_{suffix}"],
                name=f"Run {suffix.upper()}",
            )
            _insert(
                connection,
                """
                INSERT INTO uploaded_files (
                    id, workspace_id, filename, file_size
                )
                VALUES (:id, :workspace_id, :filename, 1)
                """,
                id=ids[f"file_{suffix}"],
                workspace_id=workspace_id,
                filename=f"{suffix}.csv",
            )
            _insert(
                connection,
                """
                INSERT INTO data_sources (
                    id, workspace_id, run_id, uploaded_file_id,
                    source_type, source_name
                )
                VALUES (
                    :id, :workspace_id, :run_id, :file_id,
                    'csv_upload', :source_name
                )
                """,
                id=ids[f"source_{suffix}"],
                workspace_id=workspace_id,
                run_id=ids[f"run_{suffix}"],
                file_id=ids[f"file_{suffix}"],
                source_name=f"source-{suffix}",
            )
            _insert(
                connection,
                """
                INSERT INTO ingestion_jobs (id, data_source_id)
                VALUES (:id, :source_id)
                """,
                id=ids[f"job_{suffix}"],
                source_id=ids[f"source_{suffix}"],
            )
            _insert(
                connection,
                """
                INSERT INTO metric_mappings (
                    id, data_source_id, column_name, measurement_type_id,
                    resolution_method
                )
                VALUES (
                    :id, :source_id, :column_name, :measurement_type_id, 'exact'
                )
                """,
                id=ids[f"mapping_{suffix}"],
                source_id=ids[f"source_{suffix}"],
                column_name=f"value-{suffix}",
                measurement_type_id=ids["measurement_type"],
            )
            _insert(
                connection,
                """
                INSERT INTO measurements_raw (
                    id, job_id, data_source_id, row_index, column_name
                )
                VALUES (:id, :job_id, :source_id, 0, :column_name)
                """,
                id=ids[f"raw_{suffix}"],
                job_id=ids[f"job_{suffix}"],
                source_id=ids[f"source_{suffix}"],
                column_name=f"value-{suffix}",
            )
            _insert(
                connection,
                """
                INSERT INTO analysis_runs (
                    id, workspace_id, uploaded_file_id, run_id,
                    analysis_type, method_version
                )
                VALUES (
                    :id, :workspace_id, :file_id, :run_id, 'growth', 'v1'
                )
                """,
                id=ids[f"analysis_{suffix}"],
                workspace_id=workspace_id,
                file_id=ids[f"file_{suffix}"],
                run_id=ids[f"run_{suffix}"],
            )
            _insert(
                connection,
                """
                INSERT INTO analysis_results (
                    id, analysis_run_id, result_type, measurement_type_id
                )
                VALUES (:id, :analysis_id, 'scalar', :measurement_type_id)
                """,
                id=ids[f"result_{suffix}"],
                analysis_id=ids[f"analysis_{suffix}"],
                measurement_type_id=ids["measurement_type"],
            )
            _insert(
                connection,
                """
                INSERT INTO run_events (id, run_id, event_type)
                VALUES (:id, :run_id, 'sample')
                """,
                id=ids[f"event_{suffix}"],
                run_id=ids[f"run_{suffix}"],
            )
            _insert(
                connection,
                """
                INSERT INTO measurements (
                    id, workspace_id, file_id, run_id, measurement_type_id,
                    time_hours, value_numeric
                )
                VALUES (
                    :id, :workspace_id, :file_id, :run_id,
                    :measurement_type_id, 0, 1
                )
                """,
                id=ids[f"measurement_{suffix}"],
                workspace_id=workspace_id,
                file_id=ids[f"file_{suffix}"],
                run_id=ids[f"run_{suffix}"],
                measurement_type_id=ids["measurement_type"],
            )
            _insert(
                connection,
                """
                INSERT INTO samples (
                    id, run_id, data_source_id, sample_code, run_event_id
                )
                VALUES (:id, :run_id, :source_id, :sample_code, :event_id)
                """,
                id=ids[f"sample_{suffix}"],
                run_id=ids[f"run_{suffix}"],
                source_id=ids[f"source_{suffix}"],
                sample_code=f"sample-{suffix}",
                event_id=ids[f"event_{suffix}"],
            )
            _insert(
                connection,
                """
                INSERT INTO curation_actions (
                    id, workspace_id, action_type, actor
                )
                VALUES (:id, :workspace_id, 'mark_invalid', 'test')
                """,
                id=ids[f"curation_{suffix}"],
                workspace_id=workspace_id,
            )
    return ids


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
                workspace_id, action_type, actor, reversed_by_action_id
            )
            VALUES (:workspace, 'mark_invalid', 'test', :linked_id)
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
                workspace_id, action_type, actor,
                reversed_action_id, reversed_by_action_id
            )
            VALUES (
                :workspace_id, 'reverse_action', 'test',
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
    derived_statement = """
        INSERT INTO derived_metrics (
            run_id, analysis_run_id, analysis_result_id, result_type,
            method_version, version, lineage_hash
        )
        VALUES (
            :run_id, :analysis_id, :result_id, :result_type,
            'v1', 1, :lineage_hash
        )
    """
    with engine.begin() as connection:
        connection.execute(
            text(derived_statement),
            {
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
        (ids["analysis_b"], None, "cross-analysis"),
        (None, ids["result_b"], "cross-result"),
        (ids["analysis_a"], ids["result_b"], "result-analysis-disagree"),
    ):
        _reject(
            engine,
            derived_statement,
            {
                "run_id": ids["run_a"],
                "analysis_id": analysis_id,
                "result_id": result_id,
                "result_type": result_type,
                "lineage_hash": result_type,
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
def test_ingestion_rows_preserve_source_lineage(guarded_database):
    engine = create_engine(guarded_database.migration_database_url)
    ids = _seed_workspace_graph(engine)
    _reject(
        engine,
        """
        INSERT INTO measurements_raw (
            job_id, data_source_id, row_index, column_name
        )
        VALUES (:job_id, :source_id, 1, 'invalid')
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
            raw_measurement_id, job_id, data_source_id, measurement_type_id,
            metric_mapping_id, time_hours
        )
        VALUES (
            :raw_id, :job_id, :source_id, :measurement_type,
            :mapping_id, 0
        )
    """
    with engine.begin() as connection:
        connection.execute(
            text(normalized_statement),
            {
                "raw_id": ids["raw_a"],
                "job_id": ids["job_a"],
                "source_id": ids["source_a"],
                "measurement_type": ids["measurement_type"],
                "mapping_id": ids["mapping_a"],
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
            ids["raw_a"],
            ids["job_a"],
            ids["source_b"],
            ids["mapping_b"],
        ),
        (
            ids["raw_a"],
            ids["job_a"],
            ids["source_a"],
            ids["mapping_b"],
        ),
    ):
        _reject(
            engine,
            normalized_statement,
            {
                "raw_id": raw_id,
                "job_id": job_id,
                "source_id": source_id,
                "measurement_type": ids["measurement_type"],
                "mapping_id": mapping_id,
            },
            sqlstate="23514",
        )
    engine.dispose()


@pytest.mark.integration
def test_concurrent_ingestion_retries_keep_one_source(guarded_database):
    engine = create_engine(guarded_database.migration_database_url)
    ids = _seed_workspace_graph(engine)

    def insert_retry(row_index: int) -> None:
        with engine.begin() as connection:
            _insert(
                connection,
                """
                INSERT INTO measurements_raw (
                    job_id, data_source_id, row_index, column_name
                )
                VALUES (:job_id, :source_id, :row_index, 'retry')
                """,
                job_id=ids["job_a"],
                source_id=ids["source_a"],
                row_index=row_index,
            )

    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(insert_retry, range(10, 18)))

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
    assert retry_sources == (1, 8)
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
