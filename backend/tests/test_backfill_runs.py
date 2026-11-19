"""Legacy backfill assigns only its orphan rows and publishes them atomically."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.models.domain import DataSource, Measurement, MeasurementType, Run, UploadedFile, Workspace
from scripts import backfill_runs

pytestmark = pytest.mark.integration


@pytest.fixture
def legacy(guarded_database, monkeypatch):
    monkeypatch.setattr(backfill_runs, "BATCH_SIZE", 1)
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine, expire_on_commit=False) as db:
            owners = [
                Workspace(id=uuid4(), slug=f"backfill-{i}", name=f"Backfill {i}") for i in range(2)
            ]
            db.add_all(owners)
            db.flush()
            files = [
                UploadedFile(
                    id=uuid4(),
                    workspace_id=owners[i // 2].id,
                    filename=f"legacy-{i}.csv",
                    file_size=123,
                    upload_metadata={"timezone": "UTC"},
                )
                for i in range(3)
            ]
            run = Run(id=uuid4(), workspace_id=owners[0].id, name="Existing")
            metric = db.scalar(select(MeasurementType).where(MeasurementType.code == "glucose"))
            db.add_all([*files, run])
            db.flush()
            rows = [
                Measurement(
                    id=uuid4(),
                    workspace_id=file.workspace_id,
                    file_id=file.id,
                    run_id=run.id if i == 2 else None,
                    measurement_type_id=metric.id,
                    time_hours=i,
                    value_numeric=i,
                    time_source="manual",
                )
                for i, file in enumerate([files[0], files[0], files[0], files[1], files[2]])
            ]
            db.add_all(rows)
            db.commit()
            rows[0].time_source = None
            db.commit()
            yield db, files[0], run, rows
    finally:
        engine.dispose()


def test_backfill_commits_only_target_orphans_and_one_revision(legacy):
    db, uploaded, existing, rows = legacy
    assert backfill_runs.create_run_for_file(db, uploaded, uploaded.workspace_id, dry_run=True) == (
        None,
        None,
    )
    assert (
        backfill_runs.update_measurements_for_run(
            db, uploaded.id, uuid4(), uploaded.workspace_id, dry_run=True
        )
        == 2
    )
    assert db.query(DataSource).count() == 0 and db.query(Run).count() == 1
    assert [db.get(Measurement, row.id).run_id for row in rows[:2]] == [None, None]
    assert backfill_runs.backfill_file(db, uploaded, uploaded.workspace_id) == 2
    with Session(db.bind) as observed:
        source = observed.scalar(
            select(DataSource).where(DataSource.uploaded_file_id == uploaded.id)
        )
        run = observed.get(Run, source.run_id)
        assert (run.workspace_id, run.name, run.timezone, run.data_revision) == (
            uploaded.workspace_id,
            "legacy-0",
            "UTC",
            1,
        )
        assert run.duration_hours is None
        assert source.workspace_id == uploaded.workspace_id
        assert source.source_metadata == {"backfilled": True}
        saved = [observed.get(Measurement, row.id) for row in rows]
        assert [row.run_id for row in saved] == [run.id, run.id, existing.id, None, None]
        assert [row.workspace_id for row in saved] == [row.workspace_id for row in rows]
        assert [row.time_source for row in saved] == [
            "unknown",
            "manual",
            "manual",
            "manual",
            "manual",
        ]


def test_failure_after_revision_staging_rolls_back_every_assignment(legacy, monkeypatch):
    db, uploaded, _, rows = legacy
    bump = backfill_runs.bump_run_data_revisions

    def refuse(*args, **kwargs):
        bump(*args, **kwargs)
        raise RuntimeError("publication refused")

    monkeypatch.setattr(backfill_runs, "bump_run_data_revisions", refuse)
    with pytest.raises(RuntimeError, match="publication refused"):
        backfill_runs.backfill_file(db, uploaded, uploaded.workspace_id)
    db.rollback()
    with Session(db.bind) as observed:
        assert (
            observed.scalar(select(DataSource).where(DataSource.uploaded_file_id == uploaded.id))
            is None
        )
        assert observed.query(Run).filter(Run.name == "legacy-0").count() == 0
        assert [observed.get(Measurement, row.id).run_id for row in rows[:2]] == [None, None]
