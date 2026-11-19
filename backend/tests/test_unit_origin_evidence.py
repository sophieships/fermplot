"""pH and absorbance headers resolve, and creation evidence names where each unit came from."""

import pytest

from app.db.database import SessionLocal
from app.models.domain import MeasurementType, Unit
from app.workers.ingestion import IngestionWorker
from tests.unit_resolution_support import (
    create_run,
    ingest,
    keyed,
    mapping_for,
    normalized_rows,
    prepare_ingest_env,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def ingest_env(requires_postgres, monkeypatch, tmp_path):
    api_key = prepare_ingest_env(monkeypatch, tmp_path)
    with SessionLocal() as db:
        ph = db.query(MeasurementType).filter(MeasurementType.code == "ph").one()
        ph.default_unit_id = db.query(Unit.id).filter(Unit.symbol == "pH").scalar()
        db.commit()
    return api_key


def _symbol(unit_id) -> str | None:
    with SessionLocal() as db:
        unit = db.get(Unit, unit_id) if unit_id is not None else None
        return unit.symbol if unit is not None else None


def _evidence(run_id: str, column: str) -> dict:
    return normalized_rows(run_id, column)[0].norm_metadata["scientific_unit_evidence"]


@pytest.mark.parametrize(
    ("header", "unit"),
    [("pH (pH)", "pH"), ("OD600 (AU)", "AU"), ("OD600 (OD)", "AU")],
)
def test_ph_and_absorbance_headers_resolve_and_record_the_header_as_origin(
    ingest_env, client, header, unit
):
    run_id = create_run(f"header-{unit}")
    ingest(client, ingest_env, "header.csv", f"Time (h),{header}\n0,6.8\n", run_id)

    mapping = mapping_for(run_id, header)
    assert (mapping.unit_resolution, _symbol(mapping.unit_id)) == ("resolved", unit)
    evidence = _evidence(run_id, header)
    assert _symbol(evidence["source_unit_id"]) == unit
    assert evidence["unit_origin"] == "header"


def test_a_dash_is_no_unit_and_records_no_origin(ingest_env, client):
    run_id = create_run("dash-unit")
    ingest(client, ingest_env, "dash.csv", "Time (h),Glucose (-)\n0,13.0\n", run_id)

    assert mapping_for(run_id, "Glucose (-)").unit_resolution == "explicit_unresolved"
    evidence = _evidence(run_id, "Glucose (-)")
    assert (evidence["source_unit_id"], evidence["unit_origin"]) == (None, None)


@pytest.mark.parametrize("header", ["pH", f"pH ({' ' * 50})"])
def test_a_blank_ph_unit_records_the_metric_default_without_claiming_a_reported_unit(
    ingest_env, client, header
):
    run_id = create_run("blank-ph")
    ingest(client, ingest_env, "blank.csv", f"Time (h),{header}\n0,6.8\n", run_id)

    assert mapping_for(run_id, header).unit_resolution == "absent_default"
    evidence = _evidence(run_id, header)
    assert evidence["source_unit_id"] is None
    assert _symbol(evidence["effective_unit_id"]) == "pH"
    assert evidence["unit_origin"] == "metric_default"


def _declare_and_reprocess(client, api_key, run_id, column, data_source_id, symbol) -> None:
    headers = {"X-Api-Key": api_key}
    response = client.patch(
        f"/api/metric-mappings/{mapping_for(run_id, column).id}",
        json={"unit_symbol": symbol, "confirm": True},
        headers=keyed(headers),
    )
    assert response.status_code == 200, response.text
    response = client.post(f"/api/ingestions/{data_source_id}/reprocess", headers=keyed(headers))
    assert response.status_code in {200, 202}, response.text
    with SessionLocal() as db:
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None


@pytest.mark.parametrize(
    ("column", "stated"),
    [("Glucose", "absent_default"), (f"Glucose (mg/L{' ' * 46}x)", "explicit_unresolved")],
)
def test_a_unit_declared_on_the_mapping_records_the_mapping_as_origin(
    ingest_env, client, column, stated
):
    run_id = create_run("declared-unit")
    detail = ingest(client, ingest_env, "declared.csv", f"Time (h),{column}\n0,1000\n", run_id)
    assert mapping_for(run_id, column).unit_resolution == stated

    _declare_and_reprocess(client, ingest_env, run_id, column, detail["data_source_id"], "mg/L")

    evidence = _evidence(run_id, column)
    assert _symbol(evidence["source_unit_id"]) == "mg/L"
    assert evidence["unit_origin"] == "mapping"
