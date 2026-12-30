"""pH and absorbance headers resolve, and creation evidence names where each unit came from."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.db.database import SessionLocal
from app.models.domain import CurationAction, MeasurementType, MetricMapping, Unit, UnitAlias
from app.services.audit_snapshots import mapping_state, restore_mapping_state
from app.workers.ingestion import IngestionWorker
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    adopt_default_units,
    channel_rows,
    create_run,
    ingest,
    keyed,
    mapping_for,
    prepare_ingest_env,
    run_data_admission,
    run_ingestion_worker,
    stored_unit_values,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def ingest_env(requires_postgres, monkeypatch, tmp_path):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    with SessionLocal() as db:
        ph = db.query(MeasurementType).filter(MeasurementType.code == "ph").one()
        ph.default_unit_id = db.query(Unit.id).filter(Unit.symbol == "pH").scalar()
        db.commit()
    return auth


def _symbol(unit_id) -> str | None:
    with SessionLocal() as db:
        unit = db.get(Unit, unit_id) if unit_id is not None else None
        return unit.symbol if unit is not None else None


def _evidence(run_id: str, column: str) -> dict:
    evidence = channel_rows(run_id, column)[0].unit_evidence
    assert evidence is not None
    return evidence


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


@pytest.mark.parametrize(
    ("header", "reported", "canonical"),
    [
        ("Temperature (°C)", "°C", "C"),
        ("Agitation [rpm]", "rpm", "RPM"),
        ("Dissolved oxygen [%DO]", "%DO", "%"),
    ],
)
def test_a_seeded_alias_resolves_a_spelling_the_catalog_does_not_hold(
    ingest_env, client, header, reported, canonical
):
    run_id = create_run("alias-unit-run")
    ingest(client, ingest_env, "alias.csv", f"Time (h),{header}\n0,37\n", run_id)

    mapping = mapping_for(run_id, header)
    assert (mapping.unit_resolution, mapping.unit_origin) == ("resolved", "header")
    assert mapping.unit_symbol_raw == reported
    assert _symbol(mapping.unit_id) == canonical
    with SessionLocal() as db:
        assert db.query(Unit).filter(Unit.symbol == reported).first() is None


def test_a_dash_is_no_unit_and_records_no_origin(ingest_env, client):
    run_id = create_run("dash-unit")
    ingest(client, ingest_env, "dash.csv", "Time (h),Glucose (-)\n0,13.0\n", run_id)

    mapping = mapping_for(run_id, "Glucose (-)")
    assert (mapping.unit_resolution, mapping.unit_origin) == ("explicit_unresolved", None)
    assert channel_rows(run_id, "Glucose (-)") == []


@pytest.mark.parametrize("header", ["pH", f"pH ({' ' * 50})"])
def test_a_blank_ph_unit_records_the_metric_default_without_claiming_a_reported_unit(
    ingest_env, client, header
):
    run_id = create_run("blank-ph")
    ingest(client, ingest_env, "blank.csv", f"Time (h),{header}\n0,6.8\n", run_id)

    mapping = mapping_for(run_id, header)
    assert (mapping.unit_resolution, mapping.unit_origin) == ("absent_default", "metric_default")
    evidence = _evidence(run_id, header)
    assert evidence["source_unit_id"] is None
    assert _symbol(evidence["effective_unit_id"]) == "pH"
    assert evidence["unit_origin"] == "metric_default"


def _declare_and_reprocess(client, auth, run_id, column, data_source_id, unit, *, confirm=True):
    response = client.patch(
        f"/api/metric-mappings/{mapping_for(run_id, column).id}",
        json={**unit, "confirm": confirm},
        headers=keyed({"Authorization": auth}),
    )
    assert response.status_code == 200, response.text
    assert mapping_for(run_id, column).unit_origin == "mapping"
    _reprocess(client, auth, data_source_id)


def _reprocess(client, auth, data_source_id):
    response = client.post(
        f"/api/ingestions/{data_source_id}/reprocess",
        json={"change_reason": "recalibration"},
        headers=keyed({"Authorization": auth}),
    )
    assert response.status_code in {200, 202}, response.text
    with SessionLocal() as db:
        job = IngestionWorker(db, heartbeat_session_factory=None).run_once()
        assert job is not None and job.status == "completed", job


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

    _declare_and_reprocess(
        client, ingest_env, run_id, column, detail["data_source_id"], {"unit_symbol": "mg/L"}
    )

    evidence = _evidence(run_id, column)
    assert _symbol(evidence["source_unit_id"]) == "mg/L"
    assert evidence["unit_origin"] == "mapping"


def test_a_header_unit_is_persisted_until_the_operator_replaces_it(ingest_env, client):
    column = "Glucose [g/L]"
    run_id = create_run("replace-header-unit")
    detail = ingest(client, ingest_env, "header.csv", f"Time (h),{column}\n0,1000\n", run_id)

    assert mapping_for(run_id, column).unit_origin == "header"
    assert _evidence(run_id, column)["unit_origin"] == "header"
    with SessionLocal() as db:
        unit_id = db.query(Unit.id).filter_by(symbol="mg/L").scalar()
    _declare_and_reprocess(
        client, ingest_env, run_id, column, detail["data_source_id"], {"unit_id": str(unit_id)}
    )

    evidence = _evidence(run_id, column)
    assert _symbol(evidence["source_unit_id"]) == "mg/L"
    assert evidence["unit_origin"] == "mapping"


def test_a_metric_only_remap_preserves_an_explicit_unit_clear(ingest_env, client):
    run_id = create_run("Metric-only remap")
    column = "Glucose [g/L]"
    source_id = ingest(
        client, ingest_env, "remap.csv", f"Time (h),{column},pH\n0,1.0,7.0\n", run_id
    )["data_source_id"]
    adopt_default_units({"lactate_conc": "mg/L"})
    headers = {"Authorization": ingest_env}
    cleared = client.patch(
        f"/api/metric-mappings/{mapping_for(run_id, column).id}",
        json={"clear_unit": True},
        headers=keyed(headers),
    )
    assert cleared.status_code == 200, cleared.text
    assert (cleared.json()["unit"], cleared.json()["unit_resolution"]) == (None, "absent")

    response = client.post(
        f"/api/curation/data-sources/{source_id}/columns/remap-metric",
        json={
            "column_name": column,
            "measurement_type_code": "lactate_conc",
            "reason": "Correct metric identity",
            "change_reason": "data_curation",
        },
        headers=keyed(headers),
    )
    assert response.status_code == 202, response.text
    run_ingestion_worker()
    job = client.get(response.headers["Location"], headers=headers)
    assert job.status_code == 200, job.text
    assert job.json()["status"] == "completed"
    retained = mapping_for(run_id, column)
    assert (retained.unit_id, retained.unit_resolution, retained.unit_origin) == (
        None,
        "absent",
        None,
    )
    assert stored_unit_values(run_id, "lactate_conc") == ({"mg/L"}, [1.0])


def test_redeclaring_the_header_unit_keeps_the_exact_match_admitted(ingest_env, client):
    column = "Glucose [g/L]"
    run_id = create_run("redeclared-header-unit")
    detail = ingest(client, ingest_env, "header.csv", f"Time (h),{column}\n0,13.0\n", run_id)
    original = mapping_for(run_id, column)
    assert run_data_admission(client, ingest_env, run_id) == ({"glucose": [13.0]}, [])

    _declare_and_reprocess(
        client,
        ingest_env,
        run_id,
        column,
        detail["data_source_id"],
        {"unit_id": str(original.unit_id)},
        confirm=False,
    )

    assert run_data_admission(client, ingest_env, run_id) == ({"glucose": [13.0]}, [])
    evidence = _evidence(run_id, column)
    assert (evidence["mapping_resolution_method"], evidence["mapping_confirmed"]) == (
        "exact",
        False,
    )
    assert evidence["unit_origin"] == "mapping"


def test_removing_the_default_leaves_reprocessed_unitless_evidence_without_an_origin(
    ingest_env, client
):
    run_id = create_run("removed-default")
    detail = ingest(client, ingest_env, "ph.csv", "Time (h),pH\n0,6.8\n", run_id)
    original = mapping_for(run_id, "pH")
    response = client.patch(
        f"/api/metric-mappings/{original.id}",
        json={"confirm": True},
        headers=keyed({"Authorization": ingest_env}),
    )
    assert response.status_code == 200, response.text
    assert _evidence(run_id, "pH")["unit_origin"] == "metric_default"
    with SessionLocal() as db:
        db.query(MeasurementType).filter_by(code="ph").one().default_unit_id = None
        db.commit()

    _reprocess(client, ingest_env, detail["data_source_id"])

    assert mapping_for(run_id, "pH").unit_origin == "metric_default"
    evidence = _evidence(run_id, "pH")
    assert (
        evidence["source_unit_id"],
        evidence["effective_unit_id"],
        evidence["canonical_unit_id"],
        evidence["unit_origin"],
    ) == (None, None, None, None)


def test_legacy_mapping_restore_recovers_a_header_origin_from_its_generation(ingest_env, client):
    with SessionLocal() as db:
        grams = db.query(Unit).filter_by(symbol="g/L").one()
        db.add(UnitAlias(alias="gram per liter", unit_id=grams.id))
        db.commit()
    column = "Glucose (gram per liter)"
    run_id = create_run("legacy-header-evidence")
    detail = ingest(client, ingest_env, "header.csv", f"Time (h),{column}\n0,13.0\n", run_id)
    assert detail["status"] == "completed", detail
    original = mapping_for(run_id, column)

    with SessionLocal() as db:
        mapping = db.get_one(MetricMapping, original.id)
        before = mapping_state(db, mapping)
        del before["unit_origin"]
        remap = CurationAction(
            id=uuid4(), workspace_id=INGEST_WORKSPACE_ID, created_at=datetime.now(timezone.utc)
        )
        db.query(UnitAlias).filter_by(alias="gram per liter").delete()
        mapping.unit_origin = "mapping"
        mapping.resolution_method = "manual"
        db.flush()

        restore_mapping_state(db, mapping, before, remap=remap)

        assert (mapping.unit_resolution, mapping.unit_origin) == ("resolved", "header")
        assert db.get_one(Unit, mapping.unit_id).symbol == "g/L"
