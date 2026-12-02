"""A Cedex Bio HT export uploaded with its reader becomes the samples and results of one run."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID

import pytest

from app.db.database import SessionLocal
from app.models.domain import DataSource, MeasurementType
from app.workers.ingestion import IngestionWorker
from tests.layout_profile_fixtures import SAMPLE_CODE, analyte, document, timestamp
from tests.unit_resolution_support import (
    adopt_default_units,
    create_run,
    keyed,
    prepare_ingest_env,
)

pytestmark = pytest.mark.integration

ANALYSERS = Path(__file__).parent / "fixtures" / "analysers"
V5 = "roche_cedex_bioht_v5_example01.txt"
V5_TESTS = (
    "GLN2B AC2B IGGHD LDH2D PYRB NH3B FE2D TP2B LAC2B GLYD CA2B MG2B KB NAB ASPB GLYB ASNLB "
    "GLC3B GLU2B LDH2B PHO2B"
).split()
V6 = "roche_cedex_bioht_example04.txt"
V7 = "roche_cedex_bioht_v7_example_01.txt"
V7_TESTS = (
    "GLN2B AC2B ASPB GLC3B GLU2B IGGHB LAC2B LDH2D NAB NH3B PHO2B PYRB KB FE2D TP2B GLYB CA2B "
    "MG2B ASNLB LDH2B"
).split()
V7_DILUTION = "roche_cedex_bioht_v7_dilution_and_replicates.txt"
V6_MAP = {"ODB": "od_600", "AC2B": "acetate_conc", "GLC3B": None}


@pytest.fixture
def ingest_env(requires_postgres, monkeypatch, tmp_path):
    api_key = prepare_ingest_env(monkeypatch, tmp_path)
    adopt_default_units({"od_600": "AU", "product_concentration": "g/L"})
    return api_key


def _reader(analytes: dict[str, str | None]) -> str:
    return json.dumps({"reader": "cedex_bio_ht", "analytes": analytes})


def _upload(client, api_key, run_id, name, *, upload_name=None, payload=None, **form):
    fields = {"run_id": run_id, "timezone": "Europe/Berlin", "file_kind": "assay", **form}
    payload = (ANALYSERS / name).read_bytes() if payload is None else payload
    return client.post(
        "/api/upload",
        data=fields,
        files={"file": (upload_name or name, payload, "text/plain")},
        headers=keyed({"X-Api-Key": api_key}),
    )


def _run_worker(refusal: str | None = None) -> None:
    with SessionLocal() as db:
        worker = IngestionWorker(db, heartbeat_session_factory=None)
        if refusal is None:
            assert worker.run_once() is not None
        else:
            with pytest.raises(Exception, match=refusal):
                worker.run_once()


def _job(client, api_key, job_id) -> dict:
    response = client.get(f"/api/ingestions/{job_id}", headers={"X-Api-Key": api_key})
    assert response.status_code == 200, response.text
    return response.json()


def _ingest(client, api_key, run_id, name, analytes, *, refusal=None, payload=None) -> dict:
    response = _upload(
        client, api_key, run_id, name, payload=payload, assay_reader=_reader(analytes)
    )
    assert response.status_code == 202, response.text
    _run_worker(refusal)
    return _job(client, api_key, response.json()["job_id"])


def _samples(client, api_key, run_id) -> list[dict]:
    response = client.get(f"/api/runs/{run_id}/samples", headers={"X-Api-Key": api_key})
    assert response.status_code == 200, response.text
    return response.json()["samples"]


def _read_back(client, api_key, run_id) -> tuple[dict, list]:
    headers = {"X-Api-Key": api_key}
    samples = _samples(client, api_key, run_id)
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
            result["method"],
            result["preparation"],
            result["quality"],
            result["metadata"]["source_field"],
        )
        for result in results["assay_results"]
    )
    return times, rows


def _measured_at(client, api_key, run_id) -> dict[int, str | None]:
    response = client.get(f"/api/runs/{run_id}/assay-results", headers={"X-Api-Key": api_key})
    return {
        result["metadata"]["source_row_number"]: result["metadata"].get("measured_at")
        for result in response.json()["assay_results"]
    }


def _sources(run_id: str) -> list[DataSource]:
    with SessionLocal() as db:
        return db.query(DataSource).filter(DataSource.run_id == UUID(run_id)).all()


def test_a_v6_export_creates_untimed_samples_whose_results_keep_their_measurement_time(
    ingest_env, client
):
    run_id = create_run("cedex-bio-ht")

    detail = _ingest(client, ingest_env, run_id, V6, V6_MAP)

    assert detail["status"] == "completed", detail
    times, rows = _read_back(client, ingest_env, run_id)
    assert times == dict.fromkeys(["Plate1_1", "Plate1_2", "Plate1_3"], (None, None))
    assert rows == [
        (2, "Plate1_1", "od_600", 3.6227, "AU", "ODB", "1/4", "good", "result"),
        (4, "Plate1_1", "acetate_conc", 4.72, "mM", "AC2B", "1/4", "good", "result"),
        (5, "Plate1_2", "od_600", 3.7082, "AU", "ODB", "1/4", "good", "result"),
        (7, "Plate1_2", "acetate_conc", 4.88, "mM", "AC2B", "1/4", "good", "result"),
        (8, "Plate1_3", "od_600", 3.6555, "AU", "ODB", "1/4", "good", "result"),
        (10, "Plate1_3", "acetate_conc", 4.90, "mM", "AC2B", "1/4", "good", "result"),
    ]
    assert _measured_at(client, ingest_env, run_id) == {
        2: "2022-10-20T07:44:05+00:00",
        4: "2022-10-20T07:45:25+00:00",
        5: "2022-10-20T07:45:33+00:00",
        7: "2022-10-20T07:45:55+00:00",
        8: "2022-10-20T07:46:05+00:00",
        10: "2022-10-20T07:46:27+00:00",
    }
    (source,) = _sources(run_id)
    assert (source.source_kind, source.parser_version, source.interpretation_timezone) == (
        "assay",
        "fermplot_cedex_bio_ht_v2",
        "Europe/Berlin",
    )
    assert json.loads(source.interpretation_options) == {
        "reader": "cedex_bio_ht",
        "analytes": V6_MAP,
    }


def test_results_stated_in_mg_l_mmol_l_and_u_l_take_their_canonical_values(ingest_env, client):
    with SessionLocal() as db:
        db.add(MeasurementType(code="ldh_activity", name="LDH activity"))
        db.commit()
    adopt_default_units(
        {
            "glutamine_conc": "mM",
            "acetate_conc": "g/L",
            "product_concentration": "g/L",
            "ldh_activity": "U/L",
        }
    )
    run_id = create_run("cedex-bio-ht-units")
    read = {
        "GLN2B": "glutamine_conc",
        "AC2B": "acetate_conc",
        "IGGHD": "product_concentration",
        "LDH2D": "ldh_activity",
    }

    detail = _ingest(client, ingest_env, run_id, V5, dict.fromkeys(V5_TESTS) | read)

    assert detail["status"] == "completed", detail
    response = client.get(f"/api/runs/{run_id}/assay-results", headers={"X-Api-Key": ingest_env})
    results = response.json()["assay_results"]
    assert len(results) == 32
    assert {
        result["metric_code"]: (
            result["value_numeric"],
            result["unit_symbol"],
            result["canonical_value_numeric"],
            result["canonical_unit_symbol"],
        )
        for result in results
        if result["metadata"]["source_row_number"] <= 5
    } == {
        "glutamine_conc": (5.393, "mM", 5.393, "mM"),
        "acetate_conc": (797.17, "mg/L", 797.17 / 1000, "g/L"),
        "product_concentration": (1637, "mg/L", 1.637, "g/L"),
        "ldh_activity": (4588.56, "U/L", 4588.56, "U/L"),
    }


def test_a_sample_already_drawn_on_the_run_gains_the_results_and_keeps_its_time(ingest_env, client):
    run_id = create_run("cedex-bio-ht-drawn")
    drawn = client.post(
        f"/api/runs/{run_id}/samples",
        json={
            "sample_code": "Plate1_1",
            "sample_ts_utc": "2022-10-19T22:15:00Z",
            "timezone": "Europe/Berlin",
        },
        headers=keyed({"X-Api-Key": ingest_env}),
    )
    assert drawn.status_code == 201, drawn.text
    (before,) = _samples(client, ingest_env, run_id)

    detail = _ingest(client, ingest_env, run_id, V6, V6_MAP)

    assert detail["status"] == "completed", detail
    after = {sample["sample_code"]: sample for sample in _samples(client, ingest_env, run_id)}
    assert after["Plate1_1"] == {**before, "updated_at": after["Plate1_1"]["updated_at"]}
    assert after["Plate1_1"]["sample_ts_utc"].startswith("2022-10-19T22:15:00")
    _, rows = _read_back(client, ingest_env, run_id)
    assert [(row[0], row[1], row[2]) for row in rows[:2]] == [
        (2, "Plate1_1", "od_600"),
        (4, "Plate1_1", "acetate_conc"),
    ]


def test_an_untimed_sample_takes_its_time_from_a_later_draw_log(ingest_env, client):
    run_id = create_run("cedex-bio-ht-later-draw")
    _ingest(client, ingest_env, run_id, V6, V6_MAP)
    draw_log = (
        b"sample_code,sample_timestamp,analyte,value,unit\n"
        b"Plate1_1,2022-10-20T00:15:00,glucose,4.2,g/L\n"
    )

    response = _upload(
        client, ingest_env, run_id, "draw-log.csv", payload=draw_log, upload_name="draw-log.csv"
    )
    assert response.status_code == 202, response.text
    _run_worker()

    assert _job(client, ingest_env, response.json()["job_id"])["status"] == "completed"
    times, _ = _read_back(client, ingest_env, run_id)
    assert times["Plate1_1"][1].startswith("2022-10-19T22:15:00")
    assert times["Plate1_2"] == (None, None)


def test_reprocess_reads_the_stored_reader_into_the_same_results(ingest_env, client):
    run_id = create_run("cedex-bio-ht-reprocess")
    first = _ingest(client, ingest_env, run_id, V6, V6_MAP)
    before = _read_back(client, ingest_env, run_id)

    response = client.post(
        f"/api/ingestions/{first['data_source_id']}/reprocess",
        headers=keyed({"X-Api-Key": ingest_env}),
    )
    assert response.status_code in {200, 202}, response.text
    _run_worker()

    again = _job(client, ingest_env, response.json()["id"])
    assert again["status"] == "completed", again
    assert again["id"] != first["id"]
    assert _read_back(client, ingest_env, run_id) == before


def test_the_same_export_under_a_changed_analyte_map_on_the_same_run_conflicts(ingest_env, client):
    run_id = create_run("cedex-bio-ht-reinterpret")
    first = _ingest(client, ingest_env, run_id, V6, V6_MAP)

    same = _upload(client, ingest_env, run_id, V6, assay_reader=_reader(V6_MAP))
    other = _upload(client, ingest_env, run_id, V6, assay_reader=_reader({**V6_MAP, "AC2B": None}))

    assert same.status_code == 200, same.text
    assert same.json()["is_duplicate"] is True
    assert other.status_code == 409, other.text
    assert other.json()["detail"]["code"] == "source_interpretation_conflict"
    assert other.json()["detail"]["data_source_id"] == first["data_source_id"]


@pytest.mark.parametrize(
    ("name", "analytes", "refusal", "code", "message"),
    [
        (
            V6,
            {**V6_MAP, "GLC3B": "product_concentration"},
            "not convertible",
            "assay_unit_incompatible",
            (
                "Row 3 reports product_concentration in mM, which converts to g/L only "
                "through a species formula, and species product has none. "
                "Correct the unit and upload the file again."
            ),
        ),
        (
            V7_DILUTION,
            {"IGGHD": "acetate_conc"} | dict.fromkeys(["LDH2D", "GLC3D", "ASNHD", "ASPD", "LAC2D"]),
            "repeats analyte",
            "assay_duplicate_result",
            (
                "Rows 2 and 3 repeat acetate_conc for sample 10AMB26002BR01. Only one result "
                "per sample/analyte is supported, including different methods."
            ),
        ),
    ],
)
def test_an_export_the_run_cannot_take_fails_the_job_naming_the_row(
    ingest_env, client, name, analytes, refusal, code, message
):
    run_id = create_run("cedex-bio-ht-refused")

    detail = _ingest(client, ingest_env, run_id, name, analytes, refusal=refusal)

    assert (detail["status"], detail["failure_kind"], detail["error_code"]) == (
        "dead_letter",
        "permanent",
        code,
    )
    assert detail["safe_error_message"] == message
    assert _read_back(client, ingest_env, run_id) == ({}, [])


def _edited(name: str, edits: dict[tuple[int, int], str]) -> bytes:
    lines = (ANALYSERS / name).read_bytes().split(b"\n")
    for (line, position), text in edits.items():
        cells = lines[line - 1].split(b"\t")
        cells[position] = text.encode()
        lines[line - 1] = b"\t".join(cells)
    return b"\n".join(lines)


def test_a_censored_result_is_stored_as_its_converted_bound_and_withheld_from_run_reads(
    ingest_env, client
):
    adopt_default_units(
        {
            "glutamine_conc": "mM",
            "acetate_conc": "g/L",
            "product_concentration": "g/L",
            "glucose": "g/L",
            "lactate_conc": "g/L",
        }
    )
    run_id = create_run("cedex-bio-ht-censored")
    read = {
        "GLN2B": "glutamine_conc",
        "AC2B": "acetate_conc",
        "IGGHB": "product_concentration",
        "TP2B": "glucose",
        "ASNLB": "lactate_conc",
    }
    payload = _edited(V7, {(2, 9): "> TEST RNG", (7, 10): "≤ 80", (16, 10): "≥ 4.00"})
    unread = dict.fromkeys(V7_TESTS)

    detail = _ingest(client, ingest_env, run_id, V7, unread | read, payload=payload)

    assert detail["status"] == "completed", detail
    headers = {"X-Api-Key": ingest_env}
    listed = client.get(f"/api/runs/{run_id}/assay-results", headers=headers).json()
    assert sorted(
        (
            result["metadata"]["source_row_number"],
            result["metric_code"],
            result["value_numeric"],
            result["unit_symbol"],
            result["canonical_value_numeric"],
            result["censoring"],
            result["quality"],
        )
        for result in listed["assay_results"]
    ) == [
        (2, "glutamine_conc", 0.241, "mM", 0.241, None, "suspect"),
        (3, "acetate_conc", 10.04, "mg/L", 10.04 / 1000, "left", "suspect"),
        (7, "product_concentration", 80.0, "mg/L", 80 / 1000, "left", "suspect"),
        (16, "glucose", 4.0, "g/L", 4.0, "right", "suspect"),
        (20, "lactate_conc", 0.264, "g/L", 0.264, "right", "suspect"),
    ]
    data = client.get(
        f"/api/runs/{run_id}/data",
        params={"series_representation": "acquisition-v1", "metrics": list(read.values())},
        headers=headers,
    )
    assert data.status_code == 200, data.text
    assert sorted(
        (row["variable_name"], row["ineligibility_reason"], row["count"])
        for row in data.json()["assay_eligibility_exclusions"]
    ) == [
        ("acetate_conc", "result_censored", 1),
        ("glucose", "result_censored", 1),
        ("lactate_conc", "result_censored", 1),
        ("product_concentration", "result_censored", 1),
    ]


def test_a_sign_before_anything_but_a_number_still_fails_the_job_naming_the_cell(
    ingest_env, client
):
    run_id = create_run("cedex-bio-ht-not-a-bound")
    payload = _edited(V7, {(3, 10): "<< 10.04"})

    detail = _ingest(
        client,
        ingest_env,
        run_id,
        V7,
        dict.fromkeys(V7_TESTS) | {"AC2B": "acetate_conc"},
        refusal="is not a number",
        payload=payload,
    )

    assert (detail["status"], detail["error_code"]) == ("dead_letter", "value_not_numeric")
    assert detail["safe_error_message"] == "Row 3, column 'result': '<< 10.04' is not a number."
    assert _read_back(client, ingest_env, run_id) == ({}, [])


SAMPLES_PROFILE = json.dumps(
    document(
        ["s", "t", "v"], [SAMPLE_CODE, timestamp(), analyte("glucose", "g/L")], target="samples"
    )
)


@pytest.mark.parametrize(
    "form",
    [
        {"assay_reader": _reader(V6_MAP), "file_kind": "timeseries"},
        {"assay_reader": _reader(V6_MAP), "layout_profile": SAMPLES_PROFILE},
        {"assay_reader": json.dumps({"reader": "cedex_bio_ht", "analytes": {}})},
        {"assay_reader": json.dumps({"reader": "cedex_hires", "analytes": V6_MAP})},
        {"assay_reader": json.dumps({"reader": "cedex_bio_ht", "analytes": {"OD B": "x"}})},
        {"assay_reader": "{"},
        {"assay_reader": _reader({**V6_MAP, "ODB": "od_600\u0000"})},
        {"assay_reader": _reader({**V6_MAP, "unused\u0000": None})},
    ],
    ids=[
        "timeseries",
        "layout_profile",
        "no_analytes",
        "unknown_reader",
        "spaced_code",
        "not_json",
        "nul_metric_code",
        "nul_test_code",
    ],
)
def test_an_assay_reader_the_route_cannot_take_is_refused_before_anything_is_stored(
    ingest_env, client, form
):
    run_id = create_run("cedex-bio-ht-admission")

    response = _upload(client, ingest_env, run_id, V6, **form)

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "assay_reader_invalid"
    assert _sources(run_id) == []


def test_an_assay_reader_reads_only_a_txt_export(ingest_env, client):
    run_id = create_run("cedex-bio-ht-csv-name")

    response = _upload(
        client, ingest_env, run_id, V6, upload_name="export.csv", assay_reader=_reader(V6_MAP)
    )

    assert response.status_code == 400, response.text
    assert _sources(run_id) == []
