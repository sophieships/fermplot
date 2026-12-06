"""The run list's flagged filter reads channel points as curation left them."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest

from app.models.domain import Run
from tests import test_runs_api as runs_api
from tests.test_curation_reprocess import _point, _upload_and_ingest
from tests.test_point_override_writes import GLUCOSE, Curation
from tests.unit_resolution_support import authorize_ingest_api_key

OUT_OF_RANGE_TEMP_CSV = (
    "Time (h),Glucose (g/L),OD 600,Temperature (C)\n0,13.0,0.10,20\n2,15.0,0.25,-300\n"
)


def _flagged(client, monkeypatch, *run_ids: str) -> set[str]:
    api_key = f"flagged-reader-{uuid4()}"
    authorize_ingest_api_key(monkeypatch, api_key, role="viewer")
    response = client.get(
        "/api/runs",
        params=[("flagged", "true"), *(("ids", run_id) for run_id in run_ids)],
        headers={"X-Api-Key": api_key},
    )
    assert response.status_code == 200, response.text
    return {run["id"] for run in response.json()["runs"]}


@pytest.mark.integration
def test_flagged_follows_the_latest_quality_curation_set(
    requires_postgres, client, monkeypatch, tmp_path: Path
):
    clean = _upload_and_ingest(client, monkeypatch, tmp_path / "clean")
    stored = _upload_and_ingest(
        client, monkeypatch, tmp_path / "stored", content=OUT_OF_RANGE_TEMP_CSV
    )
    runs = (clean["run_id"], stored["run_id"])
    assert _flagged(client, monkeypatch, *runs) == {stored["run_id"]}

    curation = Curation(client, monkeypatch)
    glucose = _point(clean["data_source_id"], GLUCOSE, 1)
    curation.mark("mark-suspect", glucose)
    curation.post(
        "measurements/restore-quality",
        points=[_point(stored["data_source_id"], "Temperature (C)", 1)],
        reason="Probe recalibrated",
    )
    assert _flagged(client, monkeypatch, *runs) == {clean["run_id"]}

    Curation(client, monkeypatch).post(
        "measurements/restore-quality", points=[glucose], reason="Reviewed"
    )
    assert _flagged(client, monkeypatch, *runs) == set()


@pytest.mark.integration
def test_list_runs_flagged_keeps_runs_with_a_suspect_or_bad_measurement(guarded_database):
    from dataclasses import replace

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.api.endpoints.runs import list_runs
    from app.models.domain import Measurement, MeasurementType, Workspace
    from tests.scientific_read_fixtures import establish_scientific_read_fixture

    engine = create_engine(guarded_database.database_url)
    workspace_id = uuid4()
    suspect_run, bad_run, clean_run, empty_run = uuid4(), uuid4(), uuid4(), uuid4()
    try:
        with Session(engine) as db:
            db.add(Workspace(id=workspace_id, slug=str(workspace_id), name="Flagged fixture"))
            metric = MeasurementType(
                id=uuid4(), code=f"flagged_{uuid4().hex[:8]}", name="Flagged", current_version=1
            )
            db.add(metric)
            db.flush()
            db.add_all(
                [
                    Run(id=suspect_run, workspace_id=workspace_id, name="A suspect"),
                    Run(id=bad_run, workspace_id=workspace_id, name="B bad"),
                    Run(id=clean_run, workspace_id=workspace_id, name="C clean"),
                    Run(id=empty_run, workspace_id=workspace_id, name="D no data"),
                ]
            )
            db.flush()
            db.add_all(
                Measurement(
                    id=uuid4(),
                    workspace_id=workspace_id,
                    run_id=run_id,
                    measurement_type_id=metric.id,
                    measurement_type_version=1,
                    time_hours=hours,
                    value_numeric=1.0,
                    quality=quality,
                )
                for run_id, hours, quality in [
                    (suspect_run, 0.0, "good"),
                    (suspect_run, 1.0, "suspect"),
                    (bad_run, 0.0, "bad"),
                    (clean_run, 0.0, "good"),
                    (clean_run, 1.0, "good"),
                ]
            )
            establish_scientific_read_fixture(
                db, run_ids=[suspect_run, bad_run, clean_run, empty_run]
            )
            db.commit()
            filters = replace(runs_api.TestRunEndpointsWithMocks._no_filters(), flagged=True)
            page = list_runs(
                request=runs_api.make_mock_request(),
                filters=filters,
                sort="name",
                order="asc",
                limit=50,
                offset=0,
                actor=runs_api._workspace_actor(workspace_id, "viewer"),
                db=db,
            )
            assert page.total == 2
            assert [run.name for run in page.runs] == ["A suspect", "B bad"]
    finally:
        engine.dispose()
