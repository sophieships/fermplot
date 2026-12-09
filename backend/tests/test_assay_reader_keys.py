"""A staged analyser file lists the keys its reader's analyte map must name."""

import json
from pathlib import Path

import pytest

from app.db.database import engine
from app.services import source_file_preview
from tests.unit_resolution_support import (
    adopt_default_units,
    create_run,
    prepare_ingest_env,
)
from tests.upload_fixtures import _ingest, _promote, _stage, _upload_capacity

pytestmark = pytest.mark.integration

ANALYSERS = Path(__file__).parent / "fixtures" / "analysers"
CEDEX = "roche_cedex_bioht_example04.txt"
VI_CELL = "Beckman_Vi-Cell-XR_example07_instrumentOutput.txt"
READ = {
    "cedex_bio_ht": (CEDEX, "ODB", "od_600", "bio_ht_analyte_unmapped"),
    "vi_cell_xr": (VI_CELL, "Viability (%)", "viability_percent", "report_result_unmapped"),
}


@pytest.fixture
def staging(requires_postgres, monkeypatch, tmp_path):
    headers = {"Authorization": prepare_ingest_env(monkeypatch, tmp_path)}
    adopt_default_units({"od_600": "AU", "viability_percent": "%"})
    _upload_capacity(engine, tmp_path)
    return headers


def _staged(client, headers, name: str) -> str:
    response = _stage(
        client, headers, content=(ANALYSERS / name).read_bytes(), filename=name, media="text/plain"
    )
    assert response.status_code == 201, response.text
    return response.json()["result"]["id"]


def _keys(client, headers, staged_id: str, reader: str):
    return client.get(
        f"/api/source-files/{staged_id}/assay-reader-keys",
        params={"reader": reader},
        headers=headers,
    )


def _listed(client, headers, staged_id: str, reader: str) -> list[tuple[str, str | None]]:
    response = _keys(client, headers, staged_id, reader)
    assert response.status_code == 200, response.text
    return [(key["key"], key["unit"]) for key in response.json()["keys"]]


def _results_section(name: str) -> list[str]:
    lines = (ANALYSERS / name).read_text().splitlines()
    block = lines[lines.index("Results:") + 1 : lines.index("Settings:")]
    return [line.split(" : ")[0] for line in block if line.strip()]


def test_a_cedex_export_lists_each_test_code_once_with_its_unit(staging, client):
    staged_id = _staged(client, staging, CEDEX)

    listed = _listed(client, staging, staged_id, "cedex_bio_ht")

    assert listed == [("ODB", "OD"), ("GLC3B", "mmol/L"), ("AC2B", "mmol/L")]


def test_a_vi_cell_report_lists_exactly_its_result_lines_with_the_units_they_state(staging, client):
    staged_id = _staged(client, staging, VI_CELL)

    listed = dict(_listed(client, staging, staged_id, "vi_cell_xr"))

    assert list(listed) == _results_section(VI_CELL)
    assert (listed["Viability (%)"], listed["Total viable cells / ml (x 10^6)"]) == (
        "%",
        "10^6 cells/mL",
    )
    assert listed["Images"] is None


def test_a_cedex_export_read_as_a_vi_cell_report_is_refused_with_the_format_code(staging, client):
    staged_id = _staged(client, staging, CEDEX)

    response = _keys(client, staging, staged_id, "vi_cell_xr")

    assert response.status_code == 422, response.text
    assert (response.json()["detail"]["code"], response.json()["detail"]["row"]) == (
        "report_format_unknown",
        1,
    )


def _uploaded(client, headers, reader: str, analytes: dict[str, str | None]) -> dict:
    name = READ[reader][0]
    response = _promote(
        client,
        headers,
        _staged(client, headers, name),
        create_run(f"{reader}-keys"),
        file_kind="assay",
        assay_reader=json.dumps({"reader": reader, "analytes": analytes}),
    )
    assert response.status_code == 202, response.text
    return response.json()


def _job(client, headers, job_id: str) -> dict:
    response = client.get(f"/api/ingestions/{job_id}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_a_file_over_the_preview_byte_bound_is_refused_before_it_is_read(
    staging, client, monkeypatch
):
    staged_id = _staged(client, staging, CEDEX)
    size = len((ANALYSERS / CEDEX).read_bytes())
    monkeypatch.setitem(source_file_preview.PREVIEW_BYTES, "delimited", size - 1)

    response = _keys(client, staging, staged_id, "cedex_bio_ht")

    detail = response.json()["detail"]
    assert (response.status_code, detail["code"], detail["bound"], detail["found"]) == (
        413,
        "preview_bound_exceeded",
        "bytes",
        size,
    )


@pytest.mark.parametrize("reader", sorted(READ))
def test_an_upload_mapping_every_listed_key_completes_and_one_key_short_fails(
    staging, client, reader
):
    name, picked, metric, unmapped = READ[reader]
    keys = [key for key, _ in _listed(client, staging, _staged(client, staging, name), reader)]
    analytes = {key: metric if key == picked else None for key in keys}
    dropped = next(key for key in reversed(keys) if key != picked)

    complete = _uploaded(client, staging, reader, analytes)
    _ingest()
    short = _uploaded(client, staging, reader, {k: v for k, v in analytes.items() if k != dropped})
    _ingest(refusal="analyte map")

    assert _job(client, staging, complete["job_id"])["status"] == "completed"
    failed = _job(client, staging, short["job_id"])
    assert (failed["status"], failed["error_code"]) == ("dead_letter", unmapped)
