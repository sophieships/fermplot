import pytest
from sqlalchemy import create_engine, text


@pytest.mark.integration
def test_measurement_type_code_has_a_global_unique_index(guarded_database):
    """The schema preserves the read path's global code-to-id assumption."""
    engine = create_engine(guarded_database.migration_database_url)
    try:
        with engine.connect() as connection:
            unique_indexes = connection.execute(
                text(
                    """
                    SELECT index_class.relname
                    FROM pg_index AS index_metadata
                    JOIN pg_class AS table_class
                      ON table_class.oid = index_metadata.indrelid
                    JOIN pg_namespace AS table_namespace
                      ON table_namespace.oid = table_class.relnamespace
                    JOIN pg_class AS index_class
                      ON index_class.oid = index_metadata.indexrelid
                    WHERE table_namespace.nspname = 'public'
                      AND table_class.relname = 'measurement_types'
                      AND index_metadata.indisunique
                      AND index_metadata.indisvalid
                      AND index_metadata.indpred IS NULL
                      AND (
                          SELECT array_agg(attribute.attname::text ORDER BY key.ordinality)
                          FROM unnest(index_metadata.indkey) WITH ORDINALITY
                              AS key(attnum, ordinality)
                          JOIN pg_attribute AS attribute
                            ON attribute.attrelid = table_class.oid
                           AND attribute.attnum = key.attnum
                          WHERE key.ordinality <= index_metadata.indnkeyatts
                      ) = ARRAY['code']::text[]
                    """
                )
            ).scalars().all()
    finally:
        engine.dispose()

    assert unique_indexes, (
        "measurement_types.code must remain globally unique because metric_filter "
        "and _summary_metric_reference depend on one code resolving to one id"
    )
