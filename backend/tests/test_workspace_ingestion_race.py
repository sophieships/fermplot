"""Concurrent ingestion preserves the lineage of a retried source."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from tests.migration_fixtures import _insert, _seed_workspace_graph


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
                INSERT INTO measurement_channels (
                    workspace_id, run_id, data_source_id, ingestion_job_id,
                    acquisition_id, acquisition_source_segment_id, measurement_type_id,
                    chunk_no, column_name, variable_name, variable_display_name,
                    unit_resolution, time_source, point_count,
                    first_time_hours, last_time_hours,
                    row_index, time_hours, value
                )
                VALUES (
                    :workspace_id, :run_id, :source_id, :job_id,
                    :acquisition_id, :segment_id, :metric_id,
                    1, 'retry', 'od_600', 'retry',
                    'absent', 'export', 1,
                    0.0, 0.0,
                    ARRAY[10]::integer[], ARRAY[0.0]::double precision[],
                    ARRAY[0.0]::double precision[]
                )
                """,
                workspace_id=ids["workspace_a"],
                run_id=ids["run_a"],
                source_id=ids["source_a"],
                job_id=ids["job_a"],
                acquisition_id=ids["acquisition_a"],
                segment_id=ids["segment_a"],
                metric_id=ids["metric_a"],
            )
        return "inserted"

    def mutate_source() -> str:
        barrier.wait()
        with (
            engine.connect() as connection,
            pytest.raises(IntegrityError, match="ingestion job source is immutable") as refusal,
        ):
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
        return refusal.value.orig.sqlstate

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = (
            executor.submit(insert_retry),
            executor.submit(mutate_source),
        )
        inserted, refusal = (future.result(timeout=10) for future in futures)

    with engine.connect() as connection:
        retry_sources = connection.execute(
            text(
                """
                SELECT count(DISTINCT data_source_id), count(*)
                FROM measurement_channels
                WHERE ingestion_job_id = :job_id AND column_name = 'retry'
                """
            ),
            {"job_id": ids["job_a"]},
        ).one()
    assert inserted == "inserted"
    assert refusal == "23514"
    assert retry_sources == (1, 1)
    engine.dispose()
