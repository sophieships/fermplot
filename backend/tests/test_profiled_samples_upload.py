"""Analyser exports read under a samples profile, as samples and assay results of one run."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest

from app.core.layout_profile import canonical_json
from app.db.database import SessionLocal
from app.models.domain import DataSource
from app.services import profile_library
from app.workers.ingestion import IngestionWorker
from tests.layout_profile_fixtures import SAMPLE_CODE, analyte, document, timestamp
from tests.profile_library_fixtures import VI_CELL_BLU, approve_library_profile
from tests.unit_resolution_support import (
    adopt_default_units,
    create_run,
    keyed,
    prepare_ingest_env,
)
from tests.value_fidelity_oracle import decode_assay_groups
from tests.workbook_fixtures import one_sheet, sheet_profile

pytestmark = pytest.mark.integration

ANALYSERS = Path(__file__).parent / "fixtures" / "analysers"
NOVA_FLEX2 = "nova-flex2"
CEDEX_HIRES = "cedex-hires"
VCD = "10^6 cells/mL"

CANONICAL_UNITS = {
    "viable_cell_density": VCD,
    "viability_percent": "%",
    "cell_diameter": "um",
    "glutamine_conc": "mM",
    "glutamate_conc": "mM",
    "ammonia_conc": "mM",
    "glucose": "g/L",
    "lactate_conc": "g/L",
    "osmolality": "mOsm/kg",
    "ph": "pH",
    "temperature": "C",
}


@pytest.fixture
def ingest_env(source_preview_worker, requires_postgres, monkeypatch, tmp_path):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    adopt_default_units(CANONICAL_UNITS)
    return auth


def _upload(
    client,
    auth,
    run_id,
    name,
    layout,
    *,
    file_kind="assay",
    timezone="UTC",
    data=None,
    revision=None,
):
    selection = (
        {"layout_profile": json.dumps(layout)}
        if revision is None
        else {"source_profile_revision_id": revision}
    )
    return client.post(
        "/api/upload",
        data={
            "run_id": run_id,
            "timezone": timezone,
            "file_kind": file_kind,
            **selection,
        },
        files={"file": (name, data or (ANALYSERS / name).read_bytes(), "text/csv")},
        headers=keyed({"Authorization": auth}),
    )


def _ingest(
    client, auth, run_id, name, layout, *, timezone, refusal=None, data=None, revision=None
) -> dict:
    response = _upload(
        client, auth, run_id, name, layout, timezone=timezone, data=data, revision=revision
    )
    assert response.status_code == 202, response.text
    with SessionLocal() as db:
        worker = IngestionWorker(db, heartbeat_session_factory=None)
        if refusal is None:
            assert worker.run_once() is not None
        else:
            with pytest.raises(Exception, match=refusal):
                worker.run_once()
    detail = client.get(
        f"/api/ingestions/{response.json()['job_id']}", headers={"Authorization": auth}
    )
    assert detail.status_code == 200, detail.text
    return detail.json()


def _ingest_entry(client, auth, run_id, entry_id, *, timezone, series=None):
    filename = profile_library.entry(entry_id).entry.origin.file
    data = (ANALYSERS / filename).read_bytes()
    _, revision = approve_library_profile(
        client, {"Authorization": auth}, entry_id, filename, data, timezone=timezone, series=series
    )
    return _ingest(
        client, auth, run_id, filename, None, timezone=timezone, data=data, revision=revision
    )


def _read_back(client, auth, run_id) -> tuple[dict, dict]:
    headers = {"Authorization": auth}
    samples = client.get(f"/api/runs/{run_id}/samples", headers=headers).json()["samples"]
    results = client.get(f"/api/runs/{run_id}/assay-results", headers=headers).json()
    by_id = {sample["id"]: sample for sample in samples}
    times = {
        sample["sample_code"]: datetime.fromisoformat(sample["sample_ts_utc"]) for sample in samples
    }
    values: dict[str, dict[str, tuple[float, str]]] = {code: {} for code in times}
    for result in results["assay_results"]:
        code = by_id[result["sample_id"]]["sample_code"]
        values[code][result["metric_code"]] = (result["value_numeric"], result["unit_symbol"])
    return times, values


def _at(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=UTC)


def test_a_vi_cell_blu_export_becomes_samples_with_their_density_viability_and_diameter(
    ingest_env, client
):
    run_id = create_run("vi-cell-blu")

    detail = _ingest_entry(client, ingest_env, run_id, VI_CELL_BLU, timezone="Europe/Berlin")

    assert detail["status"] == "completed", detail
    times, values = _read_back(client, ingest_env, run_id)
    expected = {
        "CLB001": (_at(2022, 3, 21, 15, 56), 0.75, 96.9, 18.51, 0.78),
        "CLB002": (_at(2022, 3, 23, 14, 15), 2.63, 96.81, 19.24, 2.72),
        "CLB003": (_at(2022, 3, 23, 15, 43), 0.53, 98.35, 17.22, 0.54),
        "CLB005": (_at(2022, 3, 24, 14, 10), 1.11, 98.18, 19.85, 1.13),
        "CLB006": (_at(2022, 3, 24, 8, 6), 0.84, 95.43, 17.95, 0.88),
        "CLB007": (_at(2022, 3, 24, 14, 16), 1.01, 97.33, 18.85, 1.04),
        "CLB008": (_at(2022, 3, 25, 10, 14), 2.45, 98.5, 19.29, 2.48),
        "CLB009": (_at(2022, 3, 25, 10, 16), 1.84, 98.3, 19.5, 1.87),
        "CLB010": (_at(2022, 3, 28, 8, 10), 3.31, 82.12, 17.46, 4.03),
        "CLB011": (_at(2022, 3, 28, 8, 12), 2.51, 72.06, 17.52, 3.48),
    }
    assert times == {code: row[0] for code, row in expected.items()}
    assert values == {
        code: {
            "viable_cell_density": (density, VCD),
            "total_cell_density": (total, VCD),
            "viability_percent": (viability, "%"),
            "cell_diameter": (diameter, "um"),
        }
        for code, (_, density, viability, diameter, total) in expected.items()
    }


def test_a_nova_flex2_export_reads_chemistry_gases_and_total_cell_density(ingest_env, client):
    run_id = create_run("nova-flex2")

    detail = _ingest_entry(client, ingest_env, run_id, NOVA_FLEX2, timezone="America/Chicago")

    assert detail["status"] == "completed", detail
    times, values = _read_back(client, ingest_env, run_id)
    chemistry = {
        "SAMPLE 0001": (_at(2021, 2, 18, 16, 28, 4), 0.56, 0.16, 0.78, 0.25, 7.34, 300.0),
        "SAMPLE 0002": (_at(2021, 2, 18, 16, 33, 17), 0.58, 0.12, 0.79, 0.25, 7.262, 303.0),
        "SAMPLE 0003": (_at(2021, 2, 18, 16, 38, 33), 0.70, 0.15, 0.76, 0.27, 7.288, None),
        "SAMPLE 0004": (_at(2021, 2, 18, 16, 41, 8), 0.59, 0.17, 0.73, 0.29, 7.215, None),
        "SAMPLE 0005": (_at(2021, 2, 18, 16, 43, 33), 0.80, 0.22, 0.67, 0.34, 7.252, None),
        "SAMPLE 0006": (_at(2021, 2, 18, 16, 46, 5), 0.47, 0.14, 0.59, 0.25, 7.278, None),
    }
    gases = {
        "SAMPLE 0001": (10.3, 197.1),
        "SAMPLE 0002": (14.5, 211.9),
        "SAMPLE 0003": (13.8, 182.0),
        "SAMPLE 0004": (17.9, 154.6),
        "SAMPLE 0005": (15.1, 158.3),
        "SAMPLE 0006": (10.1, 176.2),
    }
    totals = {"SAMPLE 0001": 0.17, "SAMPLE 0002": 0.18}
    assert times == {code: row[0] for code, row in chemistry.items()}
    assert values == {
        code: {
            "glutamine_conc": (gln, "mM"),
            "glutamate_conc": (glu, "mM"),
            "glucose": (gluc, "g/L"),
            "lactate_conc": (0.0, "g/L"),
            "ammonia_conc": (nh4, "mM"),
            "ph": (ph, "pH"),
            "temperature": (37.0, "C"),
            "pco2": (gases[code][0], "mmHg"),
            "po2": (gases[code][1], "mmHg"),
            **({"total_cell_density": (totals[code], "10^5 cells/mL")} if code in totals else {}),
            **({} if osm is None else {"osmolality": (osm, "mOsm/kg")}),
        }
        for code, (_, gln, glu, gluc, nh4, ph, osm) in chemistry.items()
    }


def test_a_cedex_hires_export_reads_only_the_selected_reactor(ingest_env, client):
    run_id = create_run("cedex-hires")

    detail = _ingest_entry(
        client, ingest_env, run_id, CEDEX_HIRES, timezone="Europe/Zurich", series="G037D0901CHO"
    )

    assert detail["status"] == "completed", detail
    times, values = _read_back(client, ingest_env, run_id)
    expected = {
        "Sample2": (_at(2021, 2, 18, 13, 12, 41), 12.1762867, 99.57142857, 2460991.345),
        "Camron_Tests": (_at(2018, 7, 25, 10, 58, 51), 13.71258354, 86.46616364, 6031177.5),
        "KV013": (_at(2018, 2, 27, 12, 27, 18), 13.73137665, 85.59999847, 5611617.5),
        "KV017": (_at(2018, 5, 30, 6, 43, 57), 14.01182365, 83.78378296, 4877387.0),
        "KV016": (_at(2018, 5, 23, 11, 1, 19), 13.63530922, 85.0, 5349392.5),
        "KV014": (_at(2018, 2, 27, 12, 27, 18), 13.63530922, 85.0, 5349392.5),
        "KV012": (_at(2018, 2, 27, 7, 53, 42), 13.61170387, 86.76470947, 6188512.5),
    }
    densities = {
        "Sample2": (2471583.847, 10592.5022),
        "Camron_Tests": (6975188.0, 944010.4375),
        "KV013": (6555628.0, 944010.4375),
        "KV017": (5821397.5, 944010.4375),
        "KV016": (6293403.0, 944010.4375),
        "KV014": (6293403.0, 944010.4375),
        "KV012": (7132523.0, 944010.4375),
    }
    assert times == {code: row[0] for code, row in expected.items()}
    assert values == {
        code: {
            "cell_diameter": (diameter, "um"),
            "viability_percent": (viability, "%"),
            "viable_cell_density": (density, "cells/mL"),
            "total_cell_density": (densities[code][0], "cells/mL"),
            "dead_cell_density": (densities[code][1], "cells/mL"),
        }
        for code, (_, diameter, viability, density) in expected.items()
    }
    (source,) = _sources(run_id)
    assert (source.source_kind, source.parser_version, source.interpretation_timezone) == (
        "assay",
        "fermplot_samples_table_v2",
        "Europe/Zurich",
    )


def _sources(run_id: str) -> list[DataSource]:
    with SessionLocal() as db:
        return db.query(DataSource).filter(DataSource.run_id == UUID(run_id)).all()


def test_a_nova_column_with_no_unit_fails_the_job_naming_it(ingest_env, client):
    run_id = create_run("nova-flex2-refused")
    entry = profile_library.entry(NOVA_FLEX2)
    layout = entry.profile.layout.model_dump(mode="json")
    column = layout["header"]["find"].index("Chemistry Flow Time")
    layout["columns"][column] = analyte("chemistry_flow_time")

    detail = _ingest(
        client,
        ingest_env,
        run_id,
        entry.entry.origin.file,
        layout,
        timezone="America/Chicago",
        refusal="names no unit",
    )

    assert (detail["status"], detail["failure_kind"], detail["error_code"]) == (
        "dead_letter",
        "permanent",
        "layout_unit_missing",
    )
    assert detail["safe_error_message"] == (
        "Row 1, column 'Chemistry Flow Time' names no unit for chemistry_flow_time, "
        "and the layout profile declares none."
    )
    assert _read_back(client, ingest_env, run_id) == ({}, {})


def test_a_censored_analyte_cell_is_stored_as_its_converted_bound_and_withheld(ingest_env, client):
    run_id = create_run("samples-censored")
    find = ["Sample", "Drawn", "Glucose (mg/L)", "Lactate (g/L)"]
    columns = [SAMPLE_CODE, timestamp(), analyte("glucose"), analyte("lactate_conc")]
    layout = document(find, columns, target="samples")
    data = (
        "Sample,Drawn,Glucose (mg/L),Lactate (g/L)\n"
        "S1,2026-03-29T01:30:00,<500,>2.5\n"
        "S2,2026-03-29T03:30:00,≤ 400,≥3\n"
        "S3,2026-03-29T05:30:00,350,1.5\n"
    ).encode()

    detail = _ingest(client, ingest_env, run_id, "samples.csv", layout, timezone="UTC", data=data)

    assert detail["status"] == "completed", detail
    headers = {"Authorization": ingest_env}
    samples = client.get(f"/api/runs/{run_id}/samples", headers=headers).json()["samples"]
    codes = {sample["id"]: sample["sample_code"] for sample in samples}
    listed = client.get(f"/api/runs/{run_id}/assay-results", headers=headers).json()
    assert sorted(
        (
            codes[result["sample_id"]],
            result["metric_code"],
            result["value_numeric"],
            result["canonical_value_numeric"],
            result["censoring"],
        )
        for result in listed["assay_results"]
    ) == [
        ("S1", "glucose", 500.0, 500 / 1000, "left"),
        ("S1", "lactate_conc", 2.5, 2.5, "right"),
        ("S2", "glucose", 400.0, 400 / 1000, "left"),
        ("S2", "lactate_conc", 3.0, 3.0, "right"),
        ("S3", "glucose", 350.0, 350 / 1000, None),
        ("S3", "lactate_conc", 1.5, 1.5, None),
    ]
    science = client.get(
        f"/api/runs/{run_id}/data",
        params={"series_representation": "acquisition-v2", "metrics": ["glucose", "lactate_conc"]},
        headers=headers,
    )
    assert science.status_code == 200, science.text
    assert sorted(
        (row["variable_name"], row["ineligibility_reason"], row["count"])
        for row in science.json()["assay_eligibility_exclusions"]
    ) == [("glucose", "result_censored", 2), ("lactate_conc", "result_censored", 2)]
    assert sorted(
        (row["metric_code"], row["canonical_value_numeric"])
        for row in decode_assay_groups(science.json()["assay_results"])
    ) == [("glucose", 350 / 1000), ("lactate_conc", 1.5)]


def test_a_samples_profile_on_a_timeseries_upload_is_refused_before_anything_is_stored(
    ingest_env, client
):
    run_id = create_run("samples-profile-timeseries")

    entry = profile_library.entry(CEDEX_HIRES)
    response = _upload(
        client,
        ingest_env,
        run_id,
        entry.entry.origin.file,
        entry.profile.layout.model_dump(mode="json"),
        file_kind="timeseries",
    )

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "layout_profile_invalid"
    assert _sources(run_id) == []


@pytest.mark.parametrize(
    ("origin", "cell", "storage"),
    [
        (None, "room temperature", {"label": "room temperature"}),
        ("lab_preset", 4, {"temperature_c": 4, "origin": "lab_preset"}),
    ],
)
def test_a_samples_workbook_becomes_samples_with_typed_times_values_and_storage(
    ingest_env, client, origin, cell, storage
):
    run_id = create_run("samples-workbook")
    find = ["Sample", "Drawn", "Glucose (g/L)", "Viability (%)", "Storage"]
    rows = [
        find,
        ["S1", datetime.fromisoformat("2026-03-29T01:30"), 4.25, 97.5, cell],
        ["S2", datetime.fromisoformat("2026-03-29T03:30"), 3.5, 96.0, None],
    ]
    columns = [
        SAMPLE_CODE,
        timestamp(),
        analyte("glucose"),
        analyte("viability_percent"),
        {"role": "sample_storage", "origin": origin},
    ]
    layout = sheet_profile(find, columns, target="samples")

    detail = _ingest(
        client,
        ingest_env,
        run_id,
        "samples.xlsx",
        json.loads(canonical_json(layout)),
        timezone="Europe/Berlin",
        data=one_sheet(rows),
    )

    assert detail["status"] == "completed", detail
    read = client.get(f"/api/runs/{run_id}/samples", headers={"Authorization": ingest_env})
    first, second = read.json()["samples"]
    assert first["storage_condition"] == storage
    assert "storage_condition" not in second
    assert _read_back(client, ingest_env, run_id) == (
        {"S1": _at(2026, 3, 29, 0, 30), "S2": _at(2026, 3, 29, 1, 30)},
        {
            "S1": {"glucose": (4.25, "g/L"), "viability_percent": (97.5, "%")},
            "S2": {"glucose": (3.5, "g/L"), "viability_percent": (96.0, "%")},
        },
    )


def test_nondetects_reach_the_run_source_without_a_numeric_result(ingest_env, client):
    run_id = create_run("undetected")
    layout = document(
        ["Sample", "Timestamp", "Glucose (g/L)", "Lactate (g/L)"],
        [SAMPLE_CODE, timestamp(), analyte("glucose"), analyte("lactate_conc")],
        target="samples",
    )
    payload = b"Sample,Timestamp,Glucose (g/L),Lactate (g/L)\nS1,2026-01-01T00:00:00Z,n.d.,2\nS2,2026-01-01T01:00:00Z,1,3\n"
    detail = _ingest(client, ingest_env, run_id, "draws.csv", layout, timezone="UTC", data=payload)
    assert detail["result"]["omitted_readings"] == 1
    sources = client.get(
        f"/api/runs/{run_id}/data-sources", headers={"Authorization": ingest_env}
    ).json()
    (group,) = sources["data_sources"][0]["omissions"]
    assert (group["code"], group["items"][0]["text"]) == ("not_detected", "n.d.")
    _, values = _read_back(client, ingest_env, run_id)
    assert values["S1"] == {"glucose": (None, "g/L"), "lactate_conc": (2, "g/L")}


def test_compare_warns_when_a_later_sample_is_not_detected(ingest_env, client):
    run = create_run("late non-detect")
    layout = document(
        ["Sample", "Timestamp", "Glucose (g/L)"],
        [SAMPLE_CODE, timestamp(), analyte("glucose")],
        target="samples",
    )
    data = (
        b"Sample,Timestamp,Glucose (g/L)\nA,2026-01-03T00:00:00Z,0.9\nB,2026-01-04T00:00:00Z,n.d.\n"
    )
    _ingest(client, ingest_env, run, "draw.csv", layout, timezone="UTC", data=data)
    response = client.post(
        "/api/runs/compare",
        headers={"Authorization": ingest_env},
        json={
            "series_representation": "acquisition-v2",
            "run_ids": [run],
            "alignment": "absolute",
            "event_anchor_kind": None,
            "metrics": ["glucose"],
        },
    )
    assert response.status_code == 200, response.text
    assert [
        w["detail"]["variable_name"]
        for w in response.json()["warnings"]
        if w["code"] == "non_numeric_skipped"
    ] == ["glucose"]
    assert response.json()["assay_series"][0]["summary"]["last"] is None
