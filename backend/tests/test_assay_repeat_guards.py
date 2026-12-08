"""Database enforcement of assay repeat identities."""

from uuid import uuid4

import pytest
from sqlalchemy import text

from tests.migration_fixtures import _refused
from tests.migration_fixtures import migrated_engine as migrated_engine

pytestmark = pytest.mark.integration
_SET_RESULT = """
    INSERT INTO assay_results
        (id, sample_id, run_id, measurement_type_id,
         acquisition_id, observation_origin, value_numeric, repeat_ordinal, method)
    VALUES (:result, :sample, :run, :metric, :set_id,
            jsonb_build_object('kind', 'manual_entry', 'entry_id', CAST(:result AS text)),
            5.4, :ordinal, :method)
"""
_IMPORTED_RESULT = """
    INSERT INTO assay_results
        (sample_id, run_id, data_source_id, ingestion_job_id, measurement_type_id,
         value_numeric, injection)
    VALUES (:sample, :run, :source, :job, :metric, :value, :injection)
"""


def _manual_set(connection, **ids):
    set_id = uuid4()
    connection.execute(
        text("""
            INSERT INTO acquisitions
                (id, workspace_id, run_id, source_kind, identity_status, native_origin)
            SELECT :set_id, workspace_id, id, 'assay', 'recorded', jsonb_build_object(
                'schema_version', 1, 'kind', 'manual_entry', 'assay_set',
                jsonb_build_object('measurement_type_id', CAST(:metric AS text), 'method', 'hplc'))
            FROM runs WHERE id = :run
        """),
        {**ids, "set_id": set_id},
    )
    return set_id


def _import_job(connection, **ids):
    source, job = uuid4(), uuid4()
    connection.execute(
        text("""
            INSERT INTO data_sources (id, workspace_id, run_id, source_type, source_kind)
            SELECT :source, workspace_id, id, 'csv_upload', 'assay' FROM runs WHERE id = :run
        """),
        {**ids, "source": source},
    )
    connection.execute(
        text("INSERT INTO ingestion_jobs (id, data_source_id) VALUES (:job, :source)"),
        {"job": job, "source": source},
    )
    return {**ids, "source": source, "job": job}


@pytest.fixture
def assay_rows(migrated_engine):
    ids = {name: uuid4() for name in ("run", "sample", "metric")}
    with migrated_engine.begin() as connection:
        for statement in (
            "INSERT INTO measurement_types (id, code, name) VALUES (:metric, 'repeat_probe', 'Repeat probe')",
            "INSERT INTO runs (id, workspace_id, name) SELECT :run, id, 'Repeat run' FROM workspaces ORDER BY slug LIMIT 1",
            "INSERT INTO samples (id, run_id, sample_code) VALUES (:sample, :run, 'S10')",
        ):
            connection.execute(text(statement), ids)
    return migrated_engine, ids


def test_manual_repeats_are_unique_and_keep_their_set_method(assay_rows):
    engine, ids = assay_rows
    with engine.begin() as connection:
        manual = {**ids, "set_id": _manual_set(connection, **ids), "result": uuid4()}
        connection.execute(text(_SET_RESULT), {**manual, "ordinal": 1, "method": "\tHPLC "})
    for ordinal, method, sqlstate in ((1, "hplc", "23505"), (2, "enzymatic", "23514")):
        actual, _ = _refused(
            engine, _SET_RESULT, {**manual, "result": uuid4(), "ordinal": ordinal, "method": method}
        )
        assert actual == sqlstate
    refused, _ = _refused(
        engine, "UPDATE assay_results SET method = 'enzymatic' WHERE id = :result", manual
    )
    assert refused == "23514"


def test_generation_index_refuses_two_results_with_blank_repeat_fields(assay_rows):
    engine, ids = assay_rows
    with engine.begin() as connection:
        lineage = {**_import_job(connection, **ids), "injection": None}
        connection.execute(text(_IMPORTED_RESULT), {**lineage, "value": 5.0})

    refused, _ = _refused(engine, _IMPORTED_RESULT, {**lineage, "value": 5.4})

    assert refused == "23505"


def test_raw_readings_cannot_disagree_with_their_value_condition(assay_rows):
    engine, ids = assay_rows
    with engine.begin() as connection:
        lineage = _import_job(connection, **ids)
    assert (
        _refused(
            engine,
            "INSERT INTO measurements_raw (job_id, data_source_id, row_index, column_name, "
            "value_numeric, value_condition) VALUES (:job, :source, 0, 'signal', NULL, 'finite')",
            lineage,
        )[0]
        == "23514"
    )
