"""How operator mapping edits affect stored readings and later reprocessing."""

from uuid import UUID

import pytest

from app.db.database import SessionLocal
from app.workers.ingestion import IngestionWorker
from tests import unit_resolution_support as support

pytestmark = pytest.mark.integration


@pytest.fixture
def headers(requires_postgres, monkeypatch, tmp_path):
    return {"X-Api-Key": support.prepare_ingest_env(monkeypatch, tmp_path)}


def _ingest(client, headers, name: str) -> tuple[UUID, UUID]:
    run_id = support.create_run(name)
    source_id = support.ingest(
        client,
        headers["X-Api-Key"],
        "edit-reprocess.csv",
        "Time (h),Glucose (g/L),pH\n0,13.0,7.0\n2,15.0,6.8\n",
        run_id,
    )["data_source_id"]
    return run_id, source_id


def _edit(client, headers, mapping_id: UUID, body: dict) -> dict:
    response = client.patch(
        f"/api/metric-mappings/{mapping_id}", json=body, headers=support.keyed(headers)
    )
    assert response.status_code == 200, response.text
    return response.json()


def _reprocess(client, headers, source_id: UUID) -> None:
    reprocess = client.post(
        f"/api/ingestions/{source_id}/reprocess", headers=support.keyed(headers)
    )
    assert reprocess.status_code == 202, reprocess.text
    with SessionLocal() as db:
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None
    job = client.get(f"/api/ingestions/{reprocess.json()['id']}", headers=headers)
    assert job.json()["status"] == "completed", job.json()


def _assert_unit_edit_kept(client, headers, body: dict) -> None:
    run_id, source_id = _ingest(client, headers, "Unconfirmed edit reprocess")
    edited = support.mapping_for(run_id, "pH")
    assert (edited.unit_id, edited.unit_resolution) == (None, "absent")

    response = _edit(client, headers, edited.id, {"unit_symbol": "g/L", **body})
    assert (response["is_confirmed"], response["resolution_method"]) == (False, "manual")
    grams_per_liter = UUID(response["unit"]["id"])

    _reprocess(client, headers, source_id)

    kept = support.mapping_for(run_id, "pH")
    assert (
        kept.id,
        kept.unit_id,
        kept.unit_resolution,
        kept.resolution_method,
        kept.is_confirmed,
    ) == (edited.id, grams_per_liter, "resolved", "manual", False)
    rows = support.normalized_rows(run_id, "pH")
    assert rows
    assert {(row.metric_mapping_id, row.original_unit_id) for row in rows} == {
        (edited.id, grams_per_liter)
    }


def test_a_mapping_unit_edit_keeps_the_stored_quality_readings(client, headers):
    run_id, _ = _ingest(client, headers, "Quality review after a mapping edit")
    mapping = support.mapping_for(run_id, "Glucose (g/L)")

    edited = _edit(client, headers, mapping.id, {"unit_symbol": "μg/L"})
    assert edited["unit"]["symbol"] == "μg/L"

    listing = client.get(
        "/api/data/normalized",
        params={"run_id": run_id, "measurement_type_id": str(mapping.measurement_type_id)},
        headers=headers,
    )
    assert listing.status_code == 200, listing.text
    assert [(row["value_numeric"], row["unit"]) for row in listing.json()["measurements"]] == [
        (13.0, "g/L"),
        (15.0, "g/L"),
    ]


def test_an_unconfirmed_operator_edit_survives_reprocess(client, headers):
    _assert_unit_edit_kept(client, headers, {})


def test_a_unit_edit_naming_another_method_is_recorded_manual_and_survives_reprocess(
    client, headers
):
    _assert_unit_edit_kept(client, headers, {"resolution_method": "fuzzy"})


def test_an_edit_that_keeps_metric_and_unit_records_the_named_method_and_is_re_resolved(
    client, headers
):
    run_id, source_id = _ingest(client, headers, "Method-only edit reprocess")
    edited = support.mapping_for(run_id, "pH")
    metric = _edit(client, headers, edited.id, {})["current_metric"]["code"]

    response = _edit(
        client, headers, edited.id, {"measurement_type_code": metric, "resolution_method": "fuzzy"}
    )
    assert (response["resolution_method"], response["unit_resolution"]) == ("fuzzy", "absent")

    _reprocess(client, headers, source_id)

    redone = support.mapping_for(run_id, "pH")
    assert redone.id != edited.id
    assert redone.resolution_method == edited.resolution_method
