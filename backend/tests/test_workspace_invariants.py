"""Database-level coverage for workspace and lineage isolation."""

from __future__ import annotations

from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from uuid import UUID, uuid4

import pytest
import psycopg
from alembic import command
from alembic.config import Config
from psycopg import sql
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError, ProgrammingError

from app.db.app_role import ensure_app_role

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def _alembic_config(database_url: str) -> Config:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", database_url)
    return config


def _psycopg_url(database_url: str, **changes: str) -> str:
    return (
        make_url(database_url)
        .set(drivername="postgresql", **changes)
        .render_as_string(hide_password=False)
    )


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
            "run_a2",
            "run_b",
            "file_a",
            "file_b",
            "source_a",
            "source_a2",
            "source_b",
            "job_a",
            "job_b",
            "mapping_a",
            "mapping_b",
            "raw_a",
            "raw_b",
            "analysis_a",
            "analysis_a2",
            "analysis_b",
            "result_a",
            "result_a2",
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
        _insert(
            connection,
            """
            INSERT INTO runs (id, workspace_id, experiment_id, name)
            VALUES (:id, :workspace_id, :experiment_id, 'Run A2')
            """,
            id=ids["run_a2"],
            workspace_id=ids["workspace_a"],
            experiment_id=ids["experiment_a"],
        )
        _insert(
            connection,
            """
            INSERT INTO data_sources (
                id, workspace_id, run_id, source_type, source_name
            )
            VALUES (
                :id, :workspace_id, :run_id, 'api_import', 'source-a2'
            )
            """,
            id=ids["source_a2"],
            workspace_id=ids["workspace_a"],
            run_id=ids["run_a2"],
        )
        _insert(
            connection,
            """
            INSERT INTO analysis_runs (
                id, workspace_id, run_id, analysis_type, method_version
            )
            VALUES (:id, :workspace_id, :run_id, 'growth', 'v1')
            """,
            id=ids["analysis_a2"],
            workspace_id=ids["workspace_a"],
            run_id=ids["run_a2"],
        )
        _insert(
            connection,
            """
            INSERT INTO analysis_results (
                id, analysis_run_id, result_type, measurement_type_id
            )
            VALUES (:id, :analysis_id, 'scalar', :measurement_type_id)
            """,
            id=ids["result_a2"],
            analysis_id=ids["analysis_a2"],
            measurement_type_id=ids["measurement_type"],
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
    initially_unlinked_measurement_id = uuid4()
    initially_unmapped_normalized_id = uuid4()
    derived_id = uuid4()
    phase_id = uuid4()
    assay_id = uuid4()
    run_metric_id = uuid4()
    with engine.begin() as connection:
        _insert(
            connection,
            """
            INSERT INTO measurements_normalized (
                id, raw_measurement_id, job_id, data_source_id,
                measurement_type_id, metric_mapping_id, time_hours
            )
            VALUES (
                :id, :raw_id, :job_id, :source_id,
                :measurement_type_id, :mapping_id, 0
            )
            """,
            id=normalized_id,
            raw_id=ids["raw_a"],
            job_id=ids["job_a"],
            source_id=ids["source_a"],
            measurement_type_id=ids["measurement_type"],
            mapping_id=ids["mapping_a"],
        )
        _insert(
            connection,
            """
            INSERT INTO measurements_normalized (
                id, raw_measurement_id, job_id, data_source_id,
                measurement_type_id, time_hours
            )
            VALUES (
                :id, :raw_id, :job_id, :source_id,
                :measurement_type_id, 1
            )
            """,
            id=initially_unmapped_normalized_id,
            raw_id=ids["raw_a"],
            job_id=ids["job_a"],
            source_id=ids["source_a"],
            measurement_type_id=ids["measurement_type"],
        )
        _insert(
            connection,
            """
            INSERT INTO measurements (
                id, workspace_id, measurement_type_id,
                time_hours, value_numeric
            )
            VALUES (
                :id, :workspace_id, :measurement_type_id, 1, 1
            )
            """,
            id=initially_unlinked_measurement_id,
            workspace_id=ids["workspace_a"],
            measurement_type_id=ids["measurement_type"],
        )
        connection.execute(
            text(
                """
                UPDATE measurements SET run_id = :run_id WHERE id = :id
                """
            ),
            {
                "run_id": ids["run_a"],
                "id": initially_unlinked_measurement_id,
            },
        )
        connection.execute(
            text(
                """
                UPDATE measurements_normalized
                SET metric_mapping_id = :mapping_id
                WHERE id = :id
                """
            ),
            {
                "mapping_id": ids["mapping_a"],
                "id": initially_unmapped_normalized_id,
            },
        )
        _insert(
            connection,
            """
            INSERT INTO derived_metrics (
                id, run_id, analysis_run_id, result_type,
                method_version, version, lineage_hash
            )
            VALUES (
                :id, :run_id, :analysis_id, 'parent-update',
                'v1', 1, 'parent-update'
            )
            """,
            id=derived_id,
            run_id=ids["run_a"],
            analysis_id=ids["analysis_a"],
        )
        _insert(
            connection,
            """
            INSERT INTO process_phases (
                id, run_id, phase_type, start_event_id, end_event_id
            )
            VALUES (
                :id, :run_id, 'production', :event_id, :event_id
            )
            """,
            id=phase_id,
            run_id=ids["run_a"],
            event_id=ids["event_a"],
        )
        _insert(
            connection,
            """
            INSERT INTO assay_results (
                id, sample_id, run_id, data_source_id,
                measurement_type_id, measurement_id, value_numeric
            )
            VALUES (
                :id, :sample_id, :run_id, :source_id,
                :measurement_type_id, :measurement_id, 1
            )
            """,
            id=assay_id,
            sample_id=ids["sample_a"],
            run_id=ids["run_a"],
            source_id=ids["source_a"],
            measurement_type_id=ids["measurement_type"],
            measurement_id=ids["measurement_a"],
        )
        _insert(
            connection,
            """
            INSERT INTO run_metrics (
                id, run_id, measurement_type_id, value_numeric
            )
            VALUES (:id, :run_id, :measurement_type_id, 1)
            """,
            id=run_metric_id,
            run_id=ids["run_a"],
            measurement_type_id=ids["measurement_type"],
        )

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
                id, workspace_id, action_type, actor,
                reversed_action_id, reversed_by_action_id
            )
            VALUES (
                :id, :workspace_id, 'reverse_action', 'test',
                :action_id, :action_id
            )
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
            id, raw_measurement_id, job_id, data_source_id,
            measurement_type_id, metric_mapping_id, time_hours
        )
        VALUES (
            :id, :raw_id, :job_id, :source_id, :measurement_type,
            :mapping_id, 0
        )
    """
    normalized_a = uuid4()
    normalized_b = uuid4()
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
def test_snapshot_repair_upgrades_existing_0012_database(guarded_database):
    database_url = guarded_database.migration_database_url
    engine = create_engine(database_url)
    config = _alembic_config(database_url)
    try:
        command.downgrade(config, "0012_corpus_load_ledger")
        ids = _seed_workspace_graph(engine)
        dual_form_job_id = uuid4()
        wrong_top_job_id = uuid4()
        wrong_worker_job_id = uuid4()
        disagreeing_job_id = uuid4()
        explicit_null_job_id = uuid4()
        with engine.begin() as connection:
            connection.execute(
                text(
                    """
                    INSERT INTO ingestion_jobs (
                        id, data_source_id, step_details
                    )
                    VALUES (
                        :job_id,
                        :source_id,
                        jsonb_build_object(
                            'workspace_id', CAST(:workspace_id AS text),
                            'worker', jsonb_build_object(
                                'workspace_id', CAST(:workspace_id AS text)
                            )
                        )
                    )
                    """
                ),
                {
                    "job_id": dual_form_job_id,
                    "source_id": ids["source_a"],
                    "workspace_id": ids["workspace_a"],
                },
            )
            connection.execute(
                text(
                    """
                    INSERT INTO ingestion_jobs (
                        id, data_source_id, step_details
                    )
                    VALUES
                        (
                            :wrong_top_id,
                            :source_id,
                            jsonb_build_object(
                                'workspace_id', CAST(:wrong_workspace_id AS text)
                            )
                        ),
                        (
                            :wrong_worker_id,
                            :source_id,
                            jsonb_build_object(
                                'worker', jsonb_build_object(
                                    'workspace_id',
                                    CAST(:wrong_workspace_id AS text)
                                )
                            )
                        ),
                        (
                            :disagreeing_id,
                            :source_id,
                            jsonb_build_object(
                                'workspace_id',
                                CAST(:workspace_id AS text),
                                'worker',
                                jsonb_build_object(
                                    'workspace_id',
                                    CAST(:wrong_workspace_id AS text)
                                )
                            )
                        ),
                        (
                            :explicit_null_id,
                            :source_id,
                            '{"workspace_id": null, "progress": 0}'::jsonb
                        )
                    """
                ),
                {
                    "wrong_top_id": wrong_top_job_id,
                    "wrong_worker_id": wrong_worker_job_id,
                    "disagreeing_id": disagreeing_job_id,
                    "explicit_null_id": explicit_null_job_id,
                    "source_id": ids["source_a"],
                    "workspace_id": ids["workspace_a"],
                    "wrong_workspace_id": ids["workspace_b"],
                },
            )

        with engine.connect() as connection:
            assert connection.scalar(
                text(
                    """
                    SELECT step_details ->> 'workspace_id'
                    FROM ingestion_jobs WHERE id = :job_id
                    """
                ),
                {"job_id": ids["job_a"]},
            ) is None

        command.upgrade(config, "0013_ingestion_snapshot_repair")
        with engine.connect() as connection:
            assert connection.scalar(
                text(
                    """
                    SELECT step_details ->> 'workspace_id'
                    FROM ingestion_jobs WHERE id = :job_id
                    """
                ),
                {"job_id": ids["job_a"]},
            ) == str(ids["workspace_a"])
            repaired = connection.execute(
                text(
                    """
                    SELECT
                        id,
                        step_details ->> 'workspace_id' AS top_workspace_id,
                        step_details #>> '{worker,workspace_id}'
                            AS worker_workspace_id
                    FROM ingestion_jobs
                    WHERE id = ANY(:job_ids)
                    """
                ),
                {
                    "job_ids": [
                        wrong_top_job_id,
                        wrong_worker_job_id,
                        disagreeing_job_id,
                        explicit_null_job_id,
                    ]
                },
            ).all()
            assert {
                row.id: (row.top_workspace_id, row.worker_workspace_id)
                for row in repaired
            } == {
                wrong_top_job_id: (str(ids["workspace_a"]), None),
                wrong_worker_job_id: (
                    str(ids["workspace_a"]),
                    str(ids["workspace_a"]),
                ),
                disagreeing_job_id: (
                    str(ids["workspace_a"]),
                    str(ids["workspace_a"]),
                ),
                explicit_null_job_id: (str(ids["workspace_a"]), None),
            }

        with engine.begin() as connection:
            connection.execute(
                text(
                    """
                    UPDATE ingestion_jobs
                    SET step_details = step_details || '{"progress": 42}'::jsonb
                    WHERE id = :job_id
                    """
                ),
                {"job_id": ids["job_a"]},
            )
            connection.execute(
                text(
                    """
                    UPDATE ingestion_jobs
                    SET step_details = jsonb_set(
                        step_details,
                        '{progress}',
                        '1'::jsonb
                    )
                    WHERE id = :job_id
                    """
                ),
                {"job_id": explicit_null_job_id},
            )

        snapshotless_job_id = uuid4()
        worker_job_id = uuid4()
        with engine.begin() as connection:
            connection.execute(
                text(
                    """
                    INSERT INTO ingestion_jobs (id, data_source_id)
                    VALUES (:job_id, :source_id)
                    """
                ),
                {
                    "job_id": snapshotless_job_id,
                    "source_id": ids["source_a"],
                },
            )
            connection.execute(
                text(
                    """
                    INSERT INTO ingestion_jobs (
                        id, data_source_id, step_details
                    )
                    VALUES (
                        :job_id,
                        :source_id,
                        jsonb_build_object(
                            'worker',
                            jsonb_build_object(
                                'workspace_id', CAST(:workspace_id AS text)
                            )
                        )
                    )
                    """
                ),
                {
                    "job_id": worker_job_id,
                    "source_id": ids["source_a"],
                    "workspace_id": ids["workspace_a"],
                },
            )
            assert connection.scalar(
                text(
                    """
                    SELECT step_details ->> 'workspace_id'
                    FROM ingestion_jobs
                    WHERE id = :job_id
                    """
                ),
                {"job_id": snapshotless_job_id},
            ) == str(ids["workspace_a"])

        with pytest.raises(ProgrammingError) as exc_info:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        """
                        UPDATE ingestion_jobs
                        SET step_details = jsonb_build_object(
                            'workspace_id', CAST(:workspace_id AS text)
                        )
                        WHERE id = :job_id
                        """
                    ),
                    {
                        "job_id": ids["job_a"],
                        "workspace_id": ids["workspace_b"],
                    },
                )
        assert exc_info.value.orig.sqlstate == "P0001"

        with pytest.raises(ProgrammingError) as exc_info:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        """
                        INSERT INTO ingestion_jobs (
                            id, data_source_id, step_details
                        )
                        VALUES (
                            :job_id,
                            :source_id,
                            jsonb_build_object(
                                'worker',
                                jsonb_build_object(
                                    'workspace_id',
                                    CAST(:workspace_id AS text)
                                )
                            )
                        )
                        """
                    ),
                    {
                        "job_id": uuid4(),
                        "source_id": ids["source_a"],
                        "workspace_id": ids["workspace_b"],
                    },
                )
        assert exc_info.value.orig.sqlstate == "P0001"

        with pytest.raises(ProgrammingError) as exc_info:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        """
                        UPDATE ingestion_jobs
                        SET step_details = jsonb_set(
                            step_details,
                            '{worker,workspace_id}',
                            to_jsonb(CAST(:workspace_id AS text))
                        )
                        WHERE id = :job_id
                        """
                    ),
                    {
                        "job_id": dual_form_job_id,
                        "workspace_id": ids["workspace_b"],
                    },
                )
        assert exc_info.value.orig.sqlstate == "P0001"

        with pytest.raises(ProgrammingError) as exc_info:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        """
                        CREATE TEMP TABLE data_sources (
                            id uuid PRIMARY KEY,
                            workspace_id uuid NOT NULL
                        )
                        """
                    )
                )
                connection.execute(
                    text(
                        """
                        INSERT INTO data_sources (id, workspace_id)
                        VALUES (:source_id, :workspace_id)
                        """
                    ),
                    {
                        "source_id": ids["source_a"],
                        "workspace_id": ids["workspace_b"],
                    },
                )
                connection.execute(
                    text(
                        """
                        INSERT INTO public.ingestion_jobs (
                            id, data_source_id, step_details
                        )
                        VALUES (
                            :job_id,
                            :source_id,
                            jsonb_build_object(
                                'workspace_id', CAST(:workspace_id AS text)
                            )
                        )
                        """
                    ),
                    {
                        "job_id": uuid4(),
                        "source_id": ids["source_a"],
                        "workspace_id": ids["workspace_b"],
                    },
                )
        assert exc_info.value.orig.sqlstate == "P0001"

        command.downgrade(config, "0012_corpus_load_ledger")
        with engine.connect() as connection:
            details = connection.scalar(
                text(
                    """
                    SELECT step_details
                    FROM ingestion_jobs WHERE id = :job_id
                    """
                ),
                {"job_id": ids["job_a"]},
            )
            assert details == {"progress": 42}
            assert connection.scalar(
                text(
                    """
                    SELECT step_details
                    FROM ingestion_jobs WHERE id = :job_id
                    """
                ),
                {"job_id": ids["job_b"]},
            ) is None
            assert connection.scalar(
                text(
                    """
                    SELECT step_details
                    FROM ingestion_jobs WHERE id = :job_id
                    """
                ),
                {"job_id": explicit_null_job_id},
            ) == {"workspace_id": None, "progress": 1}
    finally:
        engine.dispose()


@pytest.mark.integration
def test_snapshot_repair_rejects_non_object_step_details(guarded_database):
    database_url = guarded_database.migration_database_url
    engine = create_engine(database_url)
    config = _alembic_config(database_url)
    malformed_ids = [uuid4(), uuid4()]
    try:
        command.downgrade(config, "0012_corpus_load_ledger")
        ids = _seed_workspace_graph(engine)
        with engine.begin() as connection:
            connection.execute(
                text(
                    """
                    INSERT INTO ingestion_jobs (
                        id, data_source_id, step_details
                    )
                    VALUES
                        (:array_id, :source_id, '[]'::jsonb),
                        (:scalar_id, :source_id, '42'::jsonb)
                    """
                ),
                {
                    "array_id": malformed_ids[0],
                    "scalar_id": malformed_ids[1],
                    "source_id": ids["source_a"],
                },
            )

        with pytest.raises(ProgrammingError) as exc_info:
            command.upgrade(config, "0013_ingestion_snapshot_repair")
        assert exc_info.value.orig.sqlstate == "P0001"

        with engine.begin() as connection:
            connection.execute(
                text("DELETE FROM ingestion_jobs WHERE id = ANY(:job_ids)"),
                {"job_ids": malformed_ids},
            )
        command.upgrade(config, "0013_ingestion_snapshot_repair")

        for step_details in ("[]", "42"):
            with pytest.raises(ProgrammingError) as exc_info:
                with engine.begin() as connection:
                    connection.execute(
                        text(
                            """
                            INSERT INTO ingestion_jobs (
                                id, data_source_id, step_details
                            )
                            VALUES (
                                :job_id,
                                :source_id,
                                CAST(:step_details AS jsonb)
                            )
                            """
                        ),
                        {
                            "job_id": uuid4(),
                            "source_id": ids["source_a"],
                            "step_details": step_details,
                        },
                    )
            assert exc_info.value.orig.sqlstate == "P0001"
    finally:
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
                    job_id, data_source_id, row_index, column_name
                )
                VALUES (:job_id, :source_id, 10, 'retry')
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
