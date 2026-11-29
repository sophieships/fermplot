"""Concurrent ingestion preserves the lineage of a retried source."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from tests.migration_fixtures import _insert, _seed_workspace_graph


@pytest.mark.core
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

    def mutate_source() -> IntegrityError | None:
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
        except IntegrityError as refusal:
            return refusal
        return None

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
                FROM measurements_raw
                WHERE job_id = :job_id AND column_name = 'retry'
                """
            ),
            {"job_id": ids["job_a"]},
        ).one()
    assert inserted == "inserted"
    assert isinstance(refusal, IntegrityError)
    assert refusal.orig.sqlstate == "23514"
    assert retry_sources == (1, 1)
    engine.dispose()
