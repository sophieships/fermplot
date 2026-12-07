"""Revision drop_legacy_analysis_20261116_01 drops derived metrics, legacy analysis rows and columns."""

from uuid import UUID

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from tests.migration_fixtures import (
    _alembic,
    legacy_execution,
    remove_analysis_plans_for_historical_fixture,
    stored_response_job,
)
from tests.migration_fixtures import migrated_engine as migrated_engine
from tests.migration_fixtures import version_1_chunks as version_1_chunks
from tests.response_fixtures import _activate_plan, _titer_selection
from tests.response_fixtures import responses as responses
from tests.retained_execution_fixtures import prepare, publish
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "artifact_job_kind_20261116_01"
_AUDIT = (
    "INSERT INTO audit_logs (actor, action, target_type, target_id) "
    "VALUES ('migration-test', 'create', :target_type, :target_id)"
)


def _legacy_run(connection, run_id) -> tuple:
    analysis_run_id, analysis_result_id = legacy_execution(connection, run_id)
    connection.execute(
        text(
            "INSERT INTO derived_metrics (run_id, analysis_run_id, analysis_result_id, "
            "result_type, method_version, version, lineage_hash) "
            "VALUES (:run_id, :run, :result, 'growth_rate', 'legacy:v4', 1, :hash)"
        ),
        {"run_id": run_id, "run": analysis_run_id, "result": analysis_result_id, "hash": "c" * 64},
    )
    return analysis_run_id, analysis_result_id


def _stored(engine):
    with engine.connect() as connection:
        return (
            connection.execute(text("SELECT to_regclass('public.derived_metrics')")).scalar(),
            connection.execute(
                text(
                    "SELECT count(*) FROM pg_proc WHERE proname LIKE 'fermplot_check_derived_metric%' "
                    "OR proname = 'fermplot_check_analysis_inputs'"
                )
            ).scalar_one(),
            set(
                connection.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_name = 'analysis_runs' AND column_name IN "
                        "('input_measurement_ids', 'uploaded_file_id', 'selected_variables')"
                    )
                ).scalars()
            ),
            set(connection.execute(text("SELECT id, analysis_type FROM analysis_runs")).all()),
            set(connection.execute(text("SELECT id, result_type FROM analysis_results")).all()),
            set(connection.execute(text("SELECT target_type FROM audit_logs")).scalars()),
        )


def test_upgrade_drops_derived_metrics_and_legacy_runs_and_keeps_scalar_results(
    scalar_fixture, guarded_database, version_1_chunks
):
    published = publish(scalar_fixture, *prepare(scalar_fixture))
    downgraded = _alembic(guarded_database, "downgrade", PREVIOUS_REVISION)
    assert downgraded.returncode == 0, downgraded.stderr
    engine = create_engine(guarded_database.database_url)
    try:
        with engine.begin() as connection:
            connection.execute(text("DELETE FROM audit_logs"))
            legacy_run, legacy_result = _legacy_run(connection, scalar_fixture.run_id)
            for target_type in ("derived_metric", "run"):
                connection.execute(
                    text(_AUDIT), {"target_type": target_type, "target_id": str(legacy_run)}
                )
        assert _stored(engine) == (
            "derived_metrics",
            3,
            {"input_measurement_ids", "uploaded_file_id", "selected_variables"},
            {(published.execution_id, "scientific_scalar"), (legacy_run, "growth_peak")},
            {(published.result_id, "scientific_scalar"), (legacy_result, "growth_rate")},
            {"derived_metric", "run"},
        )

        upgraded = _alembic(guarded_database, "upgrade", "head")
        assert upgraded.returncode == 0, upgraded.stderr
        assert _stored(engine) == (
            None,
            0,
            set(),
            {(published.execution_id, "scientific_scalar")},
            {(published.result_id, "scientific_scalar")},
            {"run"},
        )
        with pytest.raises(IntegrityError) as refused:
            with engine.begin() as connection:
                connection.execute(
                    text(_AUDIT), {"target_type": "derived_metric", "target_id": str(legacy_run)}
                )
        assert refused.value.orig.diag.constraint_name == "audit_logs_target_type_check"
        checked = _alembic(guarded_database, "check")
        assert checked.returncode == 0, checked.stdout + checked.stderr
    finally:
        engine.dispose()


@pytest.mark.usefixtures("pre_balance_manifest_schema")
def test_a_response_job_naming_a_legacy_run_blocks_the_upgrade(
    responses, guarded_database, migrated_engine
):
    client, engine, _actor, catalogue = responses
    _activate_plan(engine, catalogue)
    _, selection, _ = _titer_selection(client, engine, catalogue, runs=1)
    run_id = UUID(selection["run_ids"][0])
    remove_analysis_plans_for_historical_fixture(guarded_database)
    downgraded = _alembic(guarded_database, "downgrade", PREVIOUS_REVISION)
    assert downgraded.returncode == 0, downgraded.stderr
    with migrated_engine.begin() as connection:
        legacy = _legacy_run(connection, run_id)
        job_id = stored_response_job(
            connection,
            version_id=selection["spec_version_ids"][0],
            run_id=run_id,
            admission_order=1,
            state="succeeded",
            attempts=1,
            revision=2,
            result=legacy,
        )

    blocked = _alembic(guarded_database, "upgrade", "head")
    assert blocked.returncode != 0
    assert "legacy analysis rows are still referenced: response_jobs=1" in blocked.stderr
    with migrated_engine.connect() as connection:
        assert (
            connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            == PREVIOUS_REVISION
        )
        assert (
            connection.execute(
                text("SELECT count(*) FROM analysis_runs WHERE id = :id"), {"id": legacy[0]}
            ).scalar_one()
            == 1
        )

    with migrated_engine.begin() as connection:
        connection.execute(text("DELETE FROM response_jobs WHERE id = :id"), {"id": job_id})
    upgraded = _alembic(guarded_database, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr
