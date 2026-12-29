"""An analyser report uploaded with its reader becomes one sample's results on the run."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID

import pytest

from app.core import nucleoview, vi_cell_xr
from app.db.database import SessionLocal
from app.models.domain import DataSource
from app.workers.ingestion import IngestionWorker
from tests.unit_resolution_support import (
    adopt_default_units,
    create_run,
    keyed,
    prepare_ingest_env,
)

pytestmark = pytest.mark.integration

ANALYSERS = Path(__file__).parent / "fixtures" / "analysers"
VI_CELL = "Beckman_Vi-Cell-XR_example07_instrumentOutput.txt"
NUCLEOVIEW = "chemometec_nucleoview_example01.csv"
READ = {
    "Viability (%)": "viability_percent",
    "Total viable cells / ml (x 10^6)": "viable_cell_density",
    "Average diameter (microns)": "cell_diameter",
    "Live (cells/ml)": "viable_cell_density",
    "Estimated cell diameter (um)": "cell_diameter",
    "Estimated cell diameter [um]": "cell_diameter",
}
MAPS = {
    "vi_cell_xr": {key: READ.get(key) for key in vi_cell_xr.SPEC.results},
    "nucleoview": {key: READ.get(key) for key in nucleoview.SPEC.results},
}


@pytest.fixture
def ingest_env(requires_postgres, monkeypatch, tmp_path):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    adopt_default_units(
        {"viable_cell_density": "10^6 cells/mL", "viability_percent": "%", "cell_diameter": "um"}
    )
    return auth


def _reader(reader: str, analytes: dict[str, str | None] | None = None) -> str:
    return json.dumps(
        {"reader": reader, "analytes": MAPS[reader] if analytes is None else analytes}
    )


def _upload(client, auth, run_id, name, *, upload_name=None, payload=None, **form):
    fields = {"run_id": run_id, "timezone": "Europe/Berlin", "file_kind": "assay", **form}
    fields = {key: value for key, value in fields.items() if value is not None}
    payload = (ANALYSERS / name).read_bytes() if payload is None else payload
    return client.post(
        "/api/upload",
        data=fields,
        files={"file": (upload_name or name, payload, "text/plain")},
        headers=keyed({"Authorization": auth}),
    )


def _run_worker(refusal: str | None = None) -> None:
    with SessionLocal() as db:
        worker = IngestionWorker(db, heartbeat_session_factory=None)
        if refusal is None:
            assert worker.run_once() is not None
        else:
            with pytest.raises(Exception, match=refusal):
                worker.run_once()


def _job(client, auth, job_id) -> dict:
    response = client.get(f"/api/ingestions/{job_id}", headers={"Authorization": auth})
    assert response.status_code == 200, response.text
    return response.json()


def _ingest(client, auth, run_id, name, reader, *, refusal=None, payload=None, **form) -> dict:
    response = _upload(
        client, auth, run_id, name, payload=payload, assay_reader=_reader(reader), **form
    )
    assert response.status_code == 202, response.text
    _run_worker(refusal)
    return _job(client, auth, response.json()["job_id"])


def _read_back(client, auth, run_id) -> tuple[dict, list]:
    headers = {"Authorization": auth}
    samples = client.get(f"/api/runs/{run_id}/samples", headers=headers).json()["samples"]
    results = client.get(f"/api/runs/{run_id}/assay-results", headers=headers).json()
    codes = {sample["id"]: sample["sample_code"] for sample in samples}
    times = {
        sample["sample_code"]: (sample["sample_time_hours"], sample["sample_ts_utc"])
        for sample in samples
    }
    rows = sorted(
        (
            result["metadata"]["source_row_number"],
            codes[result["sample_id"]],
            result["metric_code"],
            result["value_numeric"],
            result["unit_symbol"],
            result["canonical_value_numeric"],
            result["dilution_factor"],
            result["quality"],
            result["metadata"]["source_field"],
            result["metadata"]["measured_at"],
        )
        for result in results["assay_results"]
    )
    return times, rows


def _sources(run_id: str) -> list[DataSource]:
    with SessionLocal() as db:
        return db.query(DataSource).filter(DataSource.run_id == UUID(run_id)).all()


VI_CELL_MEASURED = "2023-09-29T03:21:32+00:00"
NUCLEOVIEW_MEASURED = "2023-11-20T14:30:16+00:00"
NUCLEOVIEW_SAMPLE = "20231120-0012-c-cellsABCD"
READS = {
    "vi_cell_xr": (
        VI_CELL,
        {"CLB001": (None, None)},
        [
            (19, "CLB001", "viability_percent", 97.0, "%", 97.0, 20.0, "good", "Viability (%)"),
            (
                21,
                "CLB001",
                "viable_cell_density",
                87.4,
                "10^6 cells/mL",
                87.4,
                20.0,
                "good",
                "Total viable cells / ml (x 10^6)",
            ),
            (
                22,
                "CLB001",
                "cell_diameter",
                17.3,
                "um",
                17.3,
                20.0,
                "good",
                "Average diameter (microns)",
            ),
        ],
        VI_CELL_MEASURED,
        "fermplot_vicell_xr_v2",
    ),
    "nucleoview": (
        NUCLEOVIEW,
        {NUCLEOVIEW_SAMPLE: (None, None)},
        [
            (
                4,
                NUCLEOVIEW_SAMPLE,
                "viability_percent",
                68.2,
                "%",
                68.2,
                1.0,
                "good",
                "Viability (%)",
            ),
            (
                5,
                NUCLEOVIEW_SAMPLE,
                "viable_cell_density",
                2_450_000.0,
                "cells/mL",
                2.45,
                1.0,
                "good",
                "Live (cells/ml)",
            ),
            (
                9,
                NUCLEOVIEW_SAMPLE,
                "cell_diameter",
                9.1,
                "um",
                9.1,
                1.0,
                "good",
                "Estimated cell diameter (um)",
            ),
        ],
        NUCLEOVIEW_MEASURED,
        "fermplot_nucleoview_v2",
    ),
}


@pytest.mark.parametrize("reader", list(READS))
def test_a_report_becomes_one_untimed_sample_whose_results_keep_unit_and_measurement_time(
    ingest_env, client, reader
):
    name, times, rows, measured, parser_version = READS[reader]
    run_id = create_run(f"{reader}-read")

    detail = _ingest(client, ingest_env, run_id, name, reader)

    assert detail["status"] == "completed", detail
    assert _read_back(client, ingest_env, run_id) == (times, [(*row, measured) for row in rows])
    (source,) = _sources(run_id)
    assert (source.source_kind, source.parser_version) == ("assay", parser_version)
    assert json.loads(source.interpretation_options) == {"reader": reader, "analytes": MAPS[reader]}


@pytest.mark.parametrize("reader", list(READS))
def test_reprocess_reads_the_stored_reader_into_the_same_results(ingest_env, client, reader):
    name = READS[reader][0]
    run_id = create_run(f"{reader}-reprocess")
    first = _ingest(client, ingest_env, run_id, name, reader)
    before = _read_back(client, ingest_env, run_id)

    response = client.post(
        f"/api/ingestions/{first['data_source_id']}/reprocess",
        json={"change_reason": "recalibration"},
        headers=keyed({"Authorization": ingest_env}),
    )
    assert response.status_code in {200, 202}, response.text
    _run_worker()

    again = _job(client, ingest_env, response.json()["id"])
    assert again["status"] == "completed", again
    assert _read_back(client, ingest_env, run_id) == before


def test_a_nucleoview_report_places_its_time_by_its_own_offset_with_no_declared_zone(
    ingest_env, client
):
    run_id = create_run("nucleoview-no-zone")

    detail = _ingest(client, ingest_env, run_id, NUCLEOVIEW, "nucleoview", timezone=None)

    assert detail["status"] == "completed", detail
    _, rows = _read_back(client, ingest_env, run_id)
    assert {row[-1] for row in rows} == {NUCLEOVIEW_MEASURED}


def _edited(name: str, edits: dict[str, str]) -> bytes:
    data = (ANALYSERS / name).read_bytes()
    for old, new in edits.items():
        assert data.count(old.encode()) == 1
        data = data.replace(old.encode(), new.encode())
    return data


NUCLEOVIEW_CENSORED = "chemometec_nucleoview_example05.csv"
CENSORED = {
    "vi_cell_xr": (
        VI_CELL,
        _edited(
            VI_CELL,
            {
                "Viability (%) : 97.0": "Viability (%) : ≥ 99.5",
                "Total viable cells / ml (x 10^6) : 87.4": "Total viable cells / ml (x 10^6) : < 0.5",
            },
        ),
        [
            (19, "viability_percent", 99.5, 99.5, "right"),
            (21, "viable_cell_density", 0.5, 0.5, "left"),
            (22, "cell_diameter", 17.3, 17.3, None),
        ],
    ),
    "nucleoview": (
        NUCLEOVIEW_CENSORED,
        None,
        [
            (4, "viability_percent", 68.2, 68.2, None),
            (5, "viable_cell_density", 2_450_000.0, 2.45, None),
            (9, "cell_diameter", 8.0, 8.0, "left"),
        ],
    ),
}


@pytest.mark.parametrize("reader", list(CENSORED))
def test_a_censored_result_is_stored_as_its_bound_and_withheld_from_run_reads(
    ingest_env, client, reader
):
    name, payload, results = CENSORED[reader]
    run_id = create_run(f"{reader}-censored")

    detail = _ingest(client, ingest_env, run_id, name, reader, payload=payload)

    assert detail["status"] == "completed", detail
    headers = {"Authorization": ingest_env}
    listed = client.get(f"/api/runs/{run_id}/assay-results", headers=headers).json()
    assert (
        sorted(
            (
                result["metadata"]["source_row_number"],
                result["metric_code"],
                result["value_numeric"],
                result["canonical_value_numeric"],
                result["censoring"],
            )
            for result in listed["assay_results"]
        )
        == results
    )
    data = client.get(
        f"/api/runs/{run_id}/data",
        params={
            "series_representation": "acquisition-v2",
            "metrics": ["viability_percent", "viable_cell_density", "cell_diameter"],
        },
        headers=headers,
    )
    assert data.status_code == 200, data.text
    assert sorted(
        (row["variable_name"], row["ineligibility_reason"], row["count"])
        for row in data.json()["assay_eligibility_exclusions"]
    ) == [(metric, "result_censored", 1) for _, metric, _, _, censoring in results if censoring]


@pytest.mark.parametrize(
    ("name", "reader", "payload", "form", "refusal", "code", "message"),
    [
        (
            VI_CELL,
            "vi_cell_xr",
            _edited(
                VI_CELL,
                {
                    "Total viable cells / ml (x 10^6) : 87.4": (
                        "Total viable cells / ml (x 10^6) : 10.00%"
                    )
                },
            ),
            {},
            "is not a number",
            "value_not_numeric",
            "Row 21, column 'Total viable cells / ml (x 10^6)': '10.00%' is not a number.",
        ),
        (
            VI_CELL,
            "vi_cell_xr",
            None,
            {"timezone": None},
            "naive",
            "timestamp_timezone_required",
            (
                "Row 7, column 'RunDate': timestamp '29 Sep 2023  5:21:32 AM' is naive but the "
                "upload declared no IANA timezone."
            ),
        ),
        (
            NUCLEOVIEW_CENSORED,
            "nucleoview",
            _edited(NUCLEOVIEW_CENSORED, {";<8;": ";<<8;"}),
            {},
            "is not a number",
            "value_not_numeric",
            "Row 9, column 'Estimated cell diameter [um]': '<<8' is not a number.",
        ),
        (
            "chemometec_nucleoview_example08.csv",
            "nucleoview",
            None,
            {},
            "not a NucleoView NC-200 report",
            "report_format_unknown",
            (
                "Row 1, column 'line': 'Source ID:\t99999999-00009' is not a protocol title and "
                "a blank value, so the file is not a NucleoView NC-200 report."
            ),
        ),
    ],
    ids=["density_as_percent", "vi_cell_no_zone", "nucleoview_not_a_bound", "nc_202"],
)
def test_a_report_the_run_cannot_take_fails_the_job_naming_the_line(
    ingest_env, client, name, reader, payload, form, refusal, code, message
):
    run_id = create_run(f"{reader}-refused")

    detail = _ingest(
        client, ingest_env, run_id, name, reader, refusal=refusal, payload=payload, **form
    )

    assert (detail["status"], detail["failure_kind"], detail["error_code"]) == (
        "dead_letter",
        "permanent",
        code,
    )
    assert detail["safe_error_message"] == message
    assert _read_back(client, ingest_env, run_id) == ({}, [])


@pytest.mark.parametrize(
    ("name", "form", "code"),
    [
        (
            VI_CELL,
            {"assay_reader": _reader("vi_cell_xr", {"Sample ID": "viable_cell_density"})},
            "assay_reader_invalid",
        ),
        (
            VI_CELL,
            {"assay_reader": _reader("nucleoview", MAPS["vi_cell_xr"])},
            "assay_reader_invalid",
        ),
        (NUCLEOVIEW, {"assay_reader": _reader("nucleoview", {})}, "assay_reader_invalid"),
        (
            VI_CELL,
            {"assay_reader": _reader("vi_cell_xr"), "upload_name": "report.csv"},
            "assay_reader_extension_unsupported",
        ),
        (
            NUCLEOVIEW,
            {"assay_reader": _reader("nucleoview"), "upload_name": "report.txt"},
            "assay_reader_extension_unsupported",
        ),
    ],
    ids=["not_a_result", "other_format_keys", "no_analytes", "vi_cell_as_csv", "nucleoview_as_txt"],
)
def test_a_reader_the_route_cannot_take_is_refused_before_anything_is_stored(
    ingest_env, client, name, form, code
):
    run_id = create_run("report-reader-admission")

    response = _upload(client, ingest_env, run_id, name, **form)

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == code
    assert _sources(run_id) == []
