"""Exercise immutable value changes through worker publication, API reads and Postgres."""

import json
from dataclasses import replace
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.digests import ARTIFACT_V1, canonical_bytes
from app.models.domain import (
    ExperimentResponseValueChange,
    Measurement,
    MeasurementNormalized,
    Run,
    Unit,
    Workspace,
)
from app.schemas.prepared_study import PreparedStudy
from app.services import retained_execution
from app.services.scientific_methods import version_digest
from app.workers import response_control
from tests.channel_eligibility_fixtures import rewrite_run_channels
from tests.migration_fixtures import _alembic
from tests.migration_fixtures import migrated_engine as migrated_engine
from tests.planning_fixtures import complete_retained_study
from tests.response_fixtures import (
    _activate_plan,
    _put_responses,
    _recompute,
    _spec,
    _versions,
    publish_next_response,
    system_refresh,
)
from tests.response_fixtures import responses as responses
from tests.response_fixtures import retained_study as retained_study

pytestmark = pytest.mark.integration


def _changes(study):
    with Session(study.engine) as db:
        return db.scalars(
            select(ExperimentResponseValueChange)
            .where(ExperimentResponseValueChange.experiment_id == study.experiment_id)
            .order_by(ExperimentResponseValueChange.id)
        ).all()


def _cell(study):
    matrix = study.client.get(f"/api/experiments/{study.experiment_id}/matrix")
    assert matrix.status_code == 200, matrix.text
    [row] = matrix.json()["rows"]
    [cell] = row["cells"]
    return cell


def _recalculate(study, selection=None):
    admitted = _recompute(study.client, study.experiment_id, selection or study.selection)
    assert admitted.status_code == 202, admitted.text
    return publish_next_response(study)


@pytest.fixture
def release(monkeypatch):
    """Simulate a resolver release, optionally with a different scientific value."""

    def change(value=None):
        monkeypatch.setenv("IMAGE_TAG", "resolver-test-release")
        digest = version_digest("resolver", retained_execution.RESOLVER_VERSION + 1)
        for module in (retained_execution, response_control):
            monkeypatch.setattr(module, "RESOLVER_IMPLEMENTATION_DIGEST", digest)
        if value is not None:
            evaluate = retained_execution.evaluate

            def changed_result(*args, **kwargs):
                return replace(evaluate(*args, **kwargs), value=value)

            monkeypatch.setattr(retained_execution, "evaluate", changed_result)

    return change


def test_release_records_the_exact_change_and_keeps_the_mark_after_an_equal_recompute(
    retained_study, release
):
    study = retained_study
    before = publish_next_response(study)
    old_cell = _cell(study)
    release(2.0000000000000004)
    after = _recalculate(study)
    new_cell = _cell(study)

    [change] = _changes(study)
    assert (change.previous_job_id, change.new_job_id) == (before.job_id, after.job_id)
    assert (str(change.previous_result_id), str(change.new_result_id)) == (
        old_cell["analysis_result_id"],
        new_cell["analysis_result_id"],
    )
    assert (change.previous_outcome, change.previous_value, change.previous_reason) == (
        "value",
        2.0,
        None,
    )
    assert (change.new_outcome, change.new_value, change.new_reason) == (
        "value",
        2.0000000000000004,
        None,
    )
    assert change.release == "resolver-test-release"
    assert change.causes == ["release"]
    assert new_cell["value_change"] == {
        "previous_outcome": "value",
        "previous_value": 2.0,
        "previous_reason": None,
        "new_outcome": "value",
        "new_value": 2.0000000000000004,
        "new_reason": None,
        "causes": ["release"],
        "created_at": change.created_at.isoformat().replace("+00:00", "Z"),
    }

    equal = _recalculate(study)
    current = _cell(study)
    assert current["analysis_result_id"] != new_cell["analysis_result_id"]
    assert current["value_change"] == new_cell["value_change"]
    assert len(_changes(study)) == 1
    history = study.client.get(
        f"/api/experiments/{study.experiment_id}/responses/{study.response_id}/history",
        params={"run_id": str(study.run_id)},
    )
    assert history.status_code == 200, history.text
    latest, changed, original = history.json()["entries"]
    assert latest["job_id"] == str(equal.job_id) and "value_change" not in latest
    assert changed["job_id"] == str(after.job_id)
    assert changed["value_change"] == new_cell["value_change"]
    assert original["job_id"] == str(before.job_id) and "value_change" not in original


def test_equal_value_in_a_new_release_records_no_change(retained_study, release):
    study = retained_study
    publish_next_response(study)
    release()
    _recalculate(study)
    cell = _cell(study)
    assert (cell["freshness"], cell["scalar"]["value"]) == ("current", 2.0)
    assert not _changes(study)
    assert "value_change" not in cell


@pytest.mark.parametrize("other_pins_changed", [False, True], ids=["data", "all-pins"])
def test_changed_run_records_data_cause(retained_study, release, other_pins_changed):
    study = retained_study
    publish_next_response(study)
    with Session(study.engine) as db:
        reading = db.scalars(select(Measurement).filter_by(run_id=study.run_id, time_hours=0)).one()
        reading.value_numeric = 5.0
        db.get_one(MeasurementNormalized, reading.normalized_measurement_id).value_numeric = 5.0
        rewrite_run_channels(db, study.run_id)
        db.get_one(Run, study.run_id).data_revision += 1
        if other_pins_changed:
            db.get_one(Unit, study.catalogue["unit_id"]).name = "Renamed result unit"
        db.commit()

    if other_pins_changed:
        release()
        _activate_plan(study.engine, study.catalogue, **study.plan, rationale="Updated plan")
    _recalculate(study)
    [change] = _changes(study)
    assert (change.previous_value, change.new_value) == (2.0, 4.0)
    assert set(change.causes) == (
        {"release", "catalogue", "plan", "data"} if other_pins_changed else {"data"}
    )


def test_changed_definition_records_no_change(retained_study):
    study = retained_study
    publish_next_response(study)
    edited = _put_responses(
        study.client,
        study.experiment_id,
        {
            "responses": [
                {
                    "id": study.response_id,
                    "label": "Mean",
                    "position": 1,
                    "is_primary": True,
                    "spec": _spec(study.catalogue, "max:v1"),
                }
            ]
        },
    )
    assert edited.status_code == 200, edited.text
    version = _versions(study.client, study.experiment_id)["Mean"]["active_spec"]["id"]
    _recalculate(study, {**study.selection, "spec_version_ids": [version]})
    assert _cell(study)["scalar"]["value"] == 3.0
    assert not _changes(study)


def test_completed_system_recompute_marks_live_cell_and_preserves_frozen_bytes(
    retained_study, release
):
    study = retained_study
    publish_next_response(study)
    snapshot_path = complete_retained_study(study)
    frozen = study.client.get(snapshot_path)
    assert frozen.status_code == 200, frozen.text
    matrix = frozen.json()["response_manifest"]["matrix"]
    assert "value_change" not in matrix["rows"][0]["cells"][0]
    reread = PreparedStudy.model_validate_json(json.dumps(matrix)).model_dump(mode="json")
    assert canonical_bytes(reread, ARTIFACT_V1) == canonical_bytes(matrix, ARTIFACT_V1)

    release(4.5)
    system_refresh(study, cause="Resolver release")
    published = publish_next_response(study)
    [change] = _changes(study)
    assert (change.new_job_id, change.causes, change.new_value) == (
        published.job_id,
        ["release"],
        4.5,
    )
    assert _cell(study)["value_change"]["previous_value"] == 2.0
    assert study.client.get(snapshot_path).content == frozen.content


def test_change_rows_refuse_mutation_and_foreign_runs_but_cascade_with_the_experiment(
    retained_study,
    release,
):
    study = retained_study
    publish_next_response(study)
    release(4.5)
    _recalculate(study)
    [change] = _changes(study)
    for sql in (
        "UPDATE experiment_response_value_changes SET release = 'edited' WHERE id = :id",
        "DELETE FROM experiment_response_value_changes WHERE id = :id",
    ):
        with pytest.raises(IntegrityError, match="response value changes are immutable"):
            with study.engine.begin() as connection:
                connection.execute(text(sql), {"id": change.id})

    with Session(study.engine) as db:
        workspace = Workspace(id=uuid4(), name="Foreign workspace", slug="foreign-workspace")
        db.add(workspace)
        db.flush()
        run = Run(id=uuid4(), name="Foreign run", workspace_id=workspace.id)
        db.add(run)
        db.flush()
        with pytest.raises(IntegrityError, match="response_value_changes_run_fkey"):
            db.execute(
                text("""
                INSERT INTO experiment_response_value_changes (
                    workspace_id, experiment_id, response_id, run_id, previous_job_id,
                    previous_result_id, new_job_id, new_result_id, previous_outcome,
                    previous_value, new_outcome, new_value, causes
                )
                SELECT workspace_id, experiment_id, response_id, :run, new_job_id,
                    new_result_id, previous_job_id, previous_result_id, new_outcome,
                    new_value, previous_outcome, previous_value, causes
                FROM experiment_response_value_changes WHERE id = :id
            """),
                {"run": run.id, "id": change.id},
            )
        db.rollback()

    with study.engine.begin() as connection:
        connection.execute(
            text("DELETE FROM experiments WHERE id = :id"), {"id": study.experiment_id}
        )
    assert not _changes(study)


def test_empty_change_table_downgrades_and_upgrades_again(guarded_database, migrated_engine):
    downgraded = _alembic(guarded_database, "downgrade", "system_publication_20261206_01")
    assert downgraded.returncode == 0, downgraded.stderr
    with migrated_engine.connect() as connection:
        removed = connection.execute(
            text("""
                SELECT to_regclass('public.experiment_response_value_changes'),
                       to_regprocedure('public.fermplot_guard_response_value_change()'),
                       EXISTS (
                           SELECT 1 FROM pg_constraint
                           WHERE conrelid = 'public.response_jobs'::regclass
                             AND conname = 'uq_response_jobs_cell_result'
                       )
            """)
        ).one()
        assert removed == (None, None, False)

    upgraded = _alembic(guarded_database, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr
    with migrated_engine.connect() as connection:
        row_count = connection.scalar(
            text("SELECT count(*) FROM experiment_response_value_changes")
        )
        assert row_count == 0


@pytest.mark.usefixtures("pre_balance_manifest_schema")
def test_populated_change_table_refuses_downgrade_and_keeps_immutable_rows(
    retained_study, release, guarded_database
):
    study = retained_study
    publish_next_response(study)
    release(4.5)
    _recalculate(study)
    [before] = _changes(study)
    with study.engine.connect() as connection:
        starting_revision = connection.scalar(text("SELECT version_num FROM alembic_version"))

    downgraded = _alembic(guarded_database, "downgrade", "system_publication_20261206_01")
    assert downgraded.returncode != 0
    assert "experiment_response_value_changes (row count 1)" in downgraded.stderr
    assert (
        "Restore the backup taken before the upgrade with the matching released images."
        in downgraded.stderr
    )
    with study.engine.connect() as connection:
        assert (
            connection.scalar(text("SELECT version_num FROM alembic_version")) == starting_revision
        )
    [after] = _changes(study)
    assert (after.id, after.created_at, after.causes, after.new_value) == (
        before.id,
        before.created_at,
        ["release"],
        4.5,
    )
    with pytest.raises(IntegrityError, match="response value changes are immutable"):
        with study.engine.begin() as connection:
            connection.execute(
                text("DELETE FROM experiment_response_value_changes WHERE id = :id"),
                {"id": after.id},
            )
