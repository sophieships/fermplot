"""PostgreSQL coverage for the analysis read paths that scale with a run's measurements."""

from __future__ import annotations

from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.main import app
from app.models.domain import AnalysisRun, Measurement, MeasurementType, Run
from app.services.derived_metrics import DerivedMetricService

pytestmark = pytest.mark.integration

RUN_ID = UUID("6b1f0c3e-0000-4000-8000-000000000001")
BIOMASS_ID = UUID("6b1f0c3e-0000-4000-8000-0000000000b1")
PH_ID = UUID("6b1f0c3e-0000-4000-8000-0000000000b2")
GOOD_BIOMASS_ID = UUID("6b1f0c3e-0000-4000-8000-00000000a001")
SUSPECT_PH_ID = UUID("6b1f0c3e-0000-4000-8000-00000000a002")
GOOD_PH_ID = UUID("6b1f0c3e-0000-4000-8000-00000000a003")
ANALYSIS_ID = UUID("6b1f0c3e-0000-4000-8000-00000000c001")


def _seed_run(database_url: str) -> None:
    engine = create_engine(database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            db.add_all(
                [
                    MeasurementType(
                        id=BIOMASS_ID, code="lineage_biomass", name="Biomass", current_version=1
                    ),
                    MeasurementType(id=PH_ID, code="lineage_ph", name="pH", current_version=2),
                    Run(
                        id=RUN_ID,
                        workspace_id=DEVELOPMENT_SANDBOX_ID,
                        name="Lineage hash run",
                        status="completed",
                    ),
                ]
            )
            db.flush()
            common = {"workspace_id": DEVELOPMENT_SANDBOX_ID, "run_id": RUN_ID}
            db.add_all(
                [
                    Measurement(
                        **common,
                        id=GOOD_BIOMASS_ID,
                        measurement_type_id=BIOMASS_ID,
                        measurement_type_version=1,
                        quality="good",
                        time_hours=0.5,
                        value_numeric=1.25,
                    ),
                    Measurement(
                        **common,
                        id=SUSPECT_PH_ID,
                        measurement_type_id=PH_ID,
                        measurement_type_version=2,
                        quality="suspect",
                        time_hours=1.0,
                        value_json={"reading": 6.8, "probe": "A"},
                    ),
                    Measurement(
                        **common,
                        id=GOOD_PH_ID,
                        measurement_type_id=PH_ID,
                        measurement_type_version=2,
                        quality="good",
                        time_hours=2.0,
                        value_text="7.1",
                    ),
                ]
            )
            db.flush()
            db.add(
                AnalysisRun(
                    id=ANALYSIS_ID,
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    run_id=RUN_ID,
                    analysis_type="summary",
                    method_version="test-v1",
                    quality_filter=["good", "suspect"],
                    input_measurement_ids=[str(GOOD_BIOMASS_ID), str(SUSPECT_PH_ID)],
                    status="completed",
                )
            )
            db.commit()
    finally:
        engine.dispose()


def test_lineage_hash_keeps_its_digest_without_loading_measurement_rows(guarded_database, monkeypatch):
    monkeypatch.setenv("ENV", "development")
    _seed_run(guarded_database.database_url)
    engine = create_engine(guarded_database.database_url)
    loaded_measurements: list[UUID] = []

    def observe_load(target: Measurement, _context) -> None:
        loaded_measurements.append(target.id)

    event.listen(Measurement, "load", observe_load)
    try:
        with Session(engine) as db:
            service = DerivedMetricService()
            hashes = {
                quality_filter: service.current_lineage_hash(
                    db,
                    run_id=RUN_ID,
                    quality_filter=quality_filter,
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                )
                for quality_filter in (("good",), ("good", "suspect"), ("bad",))
            }
    finally:
        event.remove(Measurement, "load", observe_load)
        engine.dispose()

    assert loaded_measurements == []
    # Literals were recorded from the ORM-row implementation on cefb83e7; stored
    # lineage hashes compare against this digest, so it must not change.
    assert hashes == {
        ("good",): "ac020c3bd54235bda40cd50a8ff36362c26c9cfbe1f6e0ba2586f860d87e1ec0",
        ("good", "suspect"): "be11ada3ffa2d1ca6a52717577c25c94b86c2bb0b236a95e107b1530b30aee1a",
        ("bad",): "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945",
    }


def test_analysis_run_list_leaves_out_input_measurement_ids(guarded_database, monkeypatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    _seed_run(guarded_database.database_url)

    with TestClient(app) as client:
        listed = client.get("/api/analysis-runs", params={"run_id": str(RUN_ID)})
        detail = client.get(f"/api/analysis-runs/{ANALYSIS_ID}")

    assert listed.status_code == 200, listed.text
    [item] = listed.json()["analysis_runs"]
    assert item["id"] == str(ANALYSIS_ID)
    assert "input_measurement_ids" not in item
    assert detail.status_code == 200, detail.text
    assert detail.json()["input_measurement_ids"] == [str(GOOD_BIOMASS_ID), str(SUSPECT_PH_ID)]
