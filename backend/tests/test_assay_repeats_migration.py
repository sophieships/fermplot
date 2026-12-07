"""Assay repeat identities across upgrades and downgrades."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, _refused, prepared_target

pytestmark = pytest.mark.integration
_PREVIOUS = "pilot_catalogue_scope_20261206"
_REVISION = "assay_repeats_20261207"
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


@pytest.fixture
def assay_history(guarded_database):
    target = prepared_target(guarded_database, "assay_repeats", _PREVIOUS)
    engine = create_engine(target.migration_database_url)
    ids = {name: uuid4() for name in ("run", "sample", "metric", "acquisition", "result")}
    try:
        with engine.begin() as connection:
            for statement in (
                """INSERT INTO measurement_types (id, code, name)
                   VALUES (:metric, 'repeat_probe', 'Repeat probe')""",
                """INSERT INTO runs (id, workspace_id, name)
                   SELECT :run, id, 'Assay repeat migration' FROM workspaces ORDER BY slug LIMIT 1""",
                "INSERT INTO samples (id, run_id, sample_code) VALUES (:sample, :run, 'S10')",
                """INSERT INTO acquisitions
                       (id, workspace_id, run_id, source_kind, identity_status, native_origin)
                   SELECT :acquisition, workspace_id, id, 'assay', 'recorded',
                          jsonb_build_object('schema_version', 1, 'kind', 'manual_entry',
                                             'entry_id', CAST(:result AS text))
                   FROM runs WHERE id = :run""",
                """INSERT INTO assay_results
                       (id, sample_id, run_id, measurement_type_id,
                        acquisition_id, observation_origin, value_numeric)
                   VALUES (:result, :sample, :run, :metric, :acquisition,
                           jsonb_build_object('kind', 'manual_entry',
                                              'entry_id', CAST(:result AS text)), 5.4)""",
            ):
                connection.execute(text(statement), ids)

        yield target, engine, ids
    finally:
        engine.dispose()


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


def test_assay_repeat_migration_round_trips_a_legacy_manual_result(assay_history):
    target, engine, ids = assay_history
    for action, destination in (
        ("upgrade", _REVISION),
        ("downgrade", _PREVIOUS),
        ("upgrade", _REVISION),
    ):
        result = _alembic(target, action, destination)
        assert result.returncode == 0, result.stdout + result.stderr
        with engine.connect() as connection:
            row = connection.execute(
                text("""
                    SELECT r.acquisition_id, r.value_numeric, a.native_origin
                    FROM assay_results r JOIN acquisitions a ON a.id = r.acquisition_id
                    WHERE r.id = :result
                """),
                ids,
            ).one()
            assert (row.acquisition_id, row.value_numeric) == (ids["acquisition"], 5.4)
            assert row.native_origin["entry_id"] == str(ids["result"])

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


@pytest.mark.parametrize("record", ["repeat field", "manual set"])
def test_downgrade_refuses_stored_repeat_identity(assay_history, record):
    target, engine, ids = assay_history
    upgraded = _alembic(target, "upgrade", _REVISION)
    assert upgraded.returncode == 0, upgraded.stderr
    with engine.begin() as connection:
        if record == "manual set":
            _manual_set(connection, **ids)
        else:
            lineage = _import_job(connection, **ids)
            connection.execute(text(_IMPORTED_RESULT), {**lineage, "value": 5.0, "injection": "A"})

    downgrade = _alembic(target, "downgrade", _PREVIOUS)

    assert downgrade.returncode == 1
    assert "Assay repeats and manual sets are retained; restore a backup" in downgrade.stderr
    with engine.connect() as connection:
        assert (
            connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            == _REVISION
        )


def test_generation_index_refuses_two_results_with_blank_repeat_fields(assay_history):
    target, engine, ids = assay_history
    upgraded = _alembic(target, "upgrade", _REVISION)
    assert upgraded.returncode == 0, upgraded.stderr
    with engine.begin() as connection:
        lineage = {**_import_job(connection, **ids), "injection": None}
        connection.execute(text(_IMPORTED_RESULT), {**lineage, "value": 5.0})

    refused, _ = _refused(engine, _IMPORTED_RESULT, {**lineage, "value": 5.4})

    assert refused == "23505"
