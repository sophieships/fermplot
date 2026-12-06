"""Analyser exports read under a samples profile, as samples and assay results of one run."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest

from app.core.layout_profile.grammar import canonical_json
from app.db.database import SessionLocal
from app.models.domain import DataSource
from app.workers.ingestion import IngestionWorker
from tests.layout_profile_fixtures import SAMPLE_CODE, SERIES_KEY, analyte, document, timestamp
from tests.unit_resolution_support import (
    adopt_default_units,
    create_run,
    keyed,
    prepare_ingest_env,
)
from tests.workbook_fixtures import one_sheet, sheet_profile

pytestmark = pytest.mark.integration

ANALYSERS = Path(__file__).parent / "fixtures" / "analysers"
VI_CELL_BLU = "Beckman_Vi-Cell-BLU_example01_utf16.csv"
NOVA_FLEX2 = "SampleResultsDEVICE1232021-02-18_104838.csv"
CEDEX_HIRES = "roche_cedex_hires_example_3.csv"
OTHER = {"role": "unread", "reason": "other"}
TEXT = {"role": "unread", "reason": "text"}
COMMENT = {"role": "unread", "reason": "comment"}
VCD = "10^6 cells/mL"

VI_CELL_FIND = [
    "Sample ID", "Cell count", "Viable cells", "Total (x10^6) cells/mL",
    "Viable (x10^6) cells/mL", "Viability (%)", "Average diameter (μm)",
    "Average viable diameter (μm)", "Average circularity", "Average viable circularity",
    "Average cells per image", "Average background intensity", "Bubble count", "Cluster count",
    "Images for analysis", "Cell type", "Minimum Diameter (μm)", "Maximum Diameter (μm)",
    "Images", "Cell sharpness", "Minimum circularity", "Decluster degree", "Aspiration cycles",
    "Viable spot brightness (%)", "Viable spot area (%)", "Mixing cycles", "Analysis date/time",
    "Reanalysis date/time", "Analysis by", "Reanalysis by", "Dilution", "Wash", "Tag",
]  # fmt: skip
VI_CELL_ROLES = {
    "Sample ID": SAMPLE_CODE,
    "Viable (x10^6) cells/mL": analyte("viable_cell_density", VCD),
    "Viability (%)": analyte("viability_percent"),
    "Average diameter (μm)": analyte("cell_diameter"),
    "Analysis date/time": timestamp("mm/dd/yyyy hh:mm"),
    **dict.fromkeys(["Cell type", "Analysis by", "Reanalysis by", "Wash", "Tag"], TEXT),
}
NOVA_FIND = [
    "Date & Time", "Sample ID", "Sample Type", "Gln", "Glu", "Gluc", "Lac", "NH4+", "Na+", "K+",
    "Ca++", "pH", "PO2", "PCO2", "Osm", "Total Density", "Viable Density", "Viability",
    "Avg. Live Diameter", "Total Live Count", "Total Cell Count", "Live Cell Std. Deviation",
    "Cell Inspection Type", "Pre-Dilution Multiplier", "Cell Density Dilution", "Valid Images",
    "Vessel ID", "Batch ID", "Cell Type", "Vessel Temperature (°C)", "Vessel Pressure (psi)",
    "Sparging O2%", "Chemistry Dilution Ratio", "pH @ Temp", "PCO2 @ Temp", "PO2 @ Temp",
    "O2 Saturation", "CO2 Saturation", "HCO3", "Chemistry Flow Time", "pH / Gas Flow Time",
    "Cell Density Flow", "Tray Location", "Time In Tray", "Sample Time", "Operator", "",
]  # fmt: skip
NOVA_ROLES = {
    "Date & Time": timestamp("mm/dd/yyyy hh:mm:ss am/pm"),
    "Sample ID": SAMPLE_CODE,
    "Gln": analyte("glutamine_conc", "mM"),
    "Glu": analyte("glutamate_conc", "mM"),
    "Gluc": analyte("glucose", "g/L"),
    "Lac": analyte("lactate_conc", "g/L"),
    "NH4+": analyte("ammonia_conc", "mM"),
    "pH": analyte("ph", "pH"),
    "Osm": analyte("osmolality", "mOsm/kg"),
    "Vessel Temperature (°C)": analyte("temperature"),
    **dict.fromkeys(
        [
            "Sample Type", "Cell Inspection Type", "Cell Density Dilution", "Vessel ID",
            "Batch ID", "Cell Type", "Chemistry Dilution Ratio", "Tray Location", "Operator",
        ],
        TEXT,
    ),
}  # fmt: skip
CEDEX_FIND = [
    "Cedex ID", "System name", "System description", "Default system", "Cedex ID (processed)",
    "System name (processed)", "System description (processed)", "Default system (processed)",
    "Workarea name", "Reactor identifer", "Sample identifer", "Data set name", "Comment",
    "Dilution", "Sample volume", "Cell type name", "Sample draw Time", "Date finished",
    "Username", "Avg Diameter", "Avg Area", "Avg Perimeter", "Avg Segm. Area",
    "Avg Compactness", "Viable Cell Count", "Dead Cell Count", "Total Object Count",
    "Viability", "Viable Cell Conc.", "Dead Cell Conc.", "Total Cell Conc.", "Std Dev.",
    "Total Cell Count", "Aggregate Rate",
]  # fmt: skip
CEDEX_ROLES = {
    "Reactor identifer": SERIES_KEY,
    "Sample identifer": SAMPLE_CODE,
    "Comment": COMMENT,
    "Sample draw Time": timestamp("mm/dd/yyyy hh:mm:ss am/pm"),
    "Avg Diameter": analyte("cell_diameter", "um"),
    "Viability": analyte("viability_percent", "%"),
    "Viable Cell Conc.": analyte("viable_cell_density", "cells/mL"),
    **dict.fromkeys(
        [
            "System name", "System description", "Default system", "System name (processed)",
            "System description (processed)", "Default system (processed)", "Workarea name",
            "Data set name", "Cell type name", "Username",
        ],
        TEXT,
    ),
}  # fmt: skip


def _layout(find, roles, **fields):
    columns = [roles.get(name, OTHER) for name in find]
    return document(find, columns, target="samples", **fields)


VI_CELL = _layout(VI_CELL_FIND, VI_CELL_ROLES, encoding="utf-16")
NOVA = _layout(NOVA_FIND, NOVA_ROLES)
CEDEX = _layout(CEDEX_FIND, CEDEX_ROLES, units="none", series="G037D0901CHO")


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
def ingest_env(requires_postgres, monkeypatch, tmp_path):
    api_key = prepare_ingest_env(monkeypatch, tmp_path)
    adopt_default_units(CANONICAL_UNITS)
    return api_key


def _upload(client, api_key, run_id, name, layout, *, file_kind="assay", timezone="UTC", data=None):
    return client.post(
        "/api/upload",
        data={
            "run_id": run_id,
            "timezone": timezone,
            "file_kind": file_kind,
            "layout_profile": json.dumps(layout),
        },
        files={"file": (name, data or (ANALYSERS / name).read_bytes(), "text/csv")},
        headers=keyed({"X-Api-Key": api_key}),
    )


def _ingest(client, api_key, run_id, name, layout, *, timezone, refusal=None, data=None) -> dict:
    response = _upload(client, api_key, run_id, name, layout, timezone=timezone, data=data)
    assert response.status_code == 202, response.text
    with SessionLocal() as db:
        worker = IngestionWorker(db, heartbeat_session_factory=None)
        if refusal is None:
            assert worker.run_once() is not None
        else:
            with pytest.raises(Exception, match=refusal):
                worker.run_once()
    detail = client.get(
        f"/api/ingestions/{response.json()['job_id']}", headers={"X-Api-Key": api_key}
    )
    assert detail.status_code == 200, detail.text
    return detail.json()


def _read_back(client, api_key, run_id) -> tuple[dict, dict]:
    headers = {"X-Api-Key": api_key}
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

    detail = _ingest(client, ingest_env, run_id, VI_CELL_BLU, VI_CELL, timezone="Europe/Berlin")

    assert detail["status"] == "completed", detail
    times, values = _read_back(client, ingest_env, run_id)
    expected = {
        "CLB001": (_at(2022, 3, 21, 15, 56), 0.75, 96.9, 18.51),
        "CLB002": (_at(2022, 3, 23, 14, 15), 2.63, 96.81, 19.24),
        "CLB003": (_at(2022, 3, 23, 15, 43), 0.53, 98.35, 17.22),
        "CLB005": (_at(2022, 3, 24, 14, 10), 1.11, 98.18, 19.85),
        "CLB006": (_at(2022, 3, 24, 8, 6), 0.84, 95.43, 17.95),
        "CLB007": (_at(2022, 3, 24, 14, 16), 1.01, 97.33, 18.85),
        "CLB008": (_at(2022, 3, 25, 10, 14), 2.45, 98.5, 19.29),
        "CLB009": (_at(2022, 3, 25, 10, 16), 1.84, 98.3, 19.5),
        "CLB010": (_at(2022, 3, 28, 8, 10), 3.31, 82.12, 17.46),
        "CLB011": (_at(2022, 3, 28, 8, 12), 2.51, 72.06, 17.52),
    }
    assert times == {code: row[0] for code, row in expected.items()}
    assert values == {
        code: {
            "viable_cell_density": (density, VCD),
            "viability_percent": (viability, "%"),
            "cell_diameter": (diameter, "um"),
        }
        for code, (_, density, viability, diameter) in expected.items()
    }


def test_a_nova_flex2_export_reads_its_chemistry_in_the_units_the_profile_declares(
    ingest_env, client
):
    run_id = create_run("nova-flex2")

    detail = _ingest(client, ingest_env, run_id, NOVA_FLEX2, NOVA, timezone="America/Chicago")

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
            **({} if osm is None else {"osmolality": (osm, "mOsm/kg")}),
        }
        for code, (_, gln, glu, gluc, nh4, ph, osm) in chemistry.items()
    }


def test_a_cedex_hires_export_reads_only_the_selected_reactor(ingest_env, client):
    run_id = create_run("cedex-hires")

    detail = _ingest(client, ingest_env, run_id, CEDEX_HIRES, CEDEX, timezone="Europe/Zurich")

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
    assert times == {code: row[0] for code, row in expected.items()}
    assert values == {
        code: {
            "cell_diameter": (diameter, "um"),
            "viability_percent": (viability, "%"),
            "viable_cell_density": (density, "cells/mL"),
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


@pytest.mark.parametrize(
    ("roles", "refusal", "code", "message"),
    [
        (
            {"Viable Density": analyte("viable_cell_density", VCD)},
            "is not a number",
            "value_not_numeric",
            "Row 3, column 'Viable Density': '10.00%' is not a number.",
        ),
        (
            {"Chemistry Flow Time": analyte("chemistry_flow_time")},
            "names no unit",
            "layout_unit_missing",
            (
                "Row 1, column 'Chemistry Flow Time' names no unit for chemistry_flow_time, "
                "and the layout profile declares none."
            ),
        ),
    ],
)
def test_a_nova_cell_the_profile_cannot_read_fails_the_job_naming_it(
    ingest_env, client, roles, refusal, code, message
):
    run_id = create_run("nova-flex2-refused")
    layout = _layout(NOVA_FIND, {**NOVA_ROLES, **roles})

    detail = _ingest(
        client, ingest_env, run_id, NOVA_FLEX2, layout, timezone="America/Chicago", refusal=refusal
    )

    assert (detail["status"], detail["failure_kind"], detail["error_code"]) == (
        "dead_letter",
        "permanent",
        code,
    )
    assert detail["safe_error_message"] == message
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
    headers = {"X-Api-Key": ingest_env}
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
        params={"series_representation": "acquisition-v1", "metrics": ["glucose", "lactate_conc"]},
        headers=headers,
    )
    assert science.status_code == 200, science.text
    assert sorted(
        (row["variable_name"], row["ineligibility_reason"], row["count"])
        for row in science.json()["assay_eligibility_exclusions"]
    ) == [("glucose", "result_censored", 2), ("lactate_conc", "result_censored", 2)]
    assert sorted(
        (row["metric_code"], row["canonical_value_numeric"])
        for row in science.json()["assay_results"]
    ) == [("glucose", 350 / 1000), ("lactate_conc", 1.5)]


def test_a_samples_profile_on_a_timeseries_upload_is_refused_before_anything_is_stored(
    ingest_env, client
):
    run_id = create_run("samples-profile-timeseries")

    response = _upload(client, ingest_env, run_id, CEDEX_HIRES, CEDEX, file_kind="timeseries")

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
    read = client.get(f"/api/runs/{run_id}/samples", headers={"X-Api-Key": ingest_env})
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


def test_a_value_too_large_for_its_analyte_unit_fails_the_job_naming_the_cell(ingest_env, client):
    adopt_default_units({"glucose": "mg/L"})
    run_id = create_run("samples-overflow")
    find = ["Sample", "Drawn", "Glucose (g/L)"]
    layout = document(find, [SAMPLE_CODE, timestamp(), analyte("glucose")], target="samples")
    data = b"Sample,Drawn,Glucose (g/L)\nS1,2026-03-29T01:30:00Z,1\nS2,2026-03-29T03:30:00Z,1e308\n"

    detail = _ingest(
        client,
        ingest_env,
        run_id,
        "overflow.csv",
        layout,
        timezone="UTC",
        refusal="g/L is too large to convert to mg/L",
        data=data,
    )

    assert (detail["status"], detail["job_attempt"], detail["error_code"]) == (
        "dead_letter",
        1,
        "non_finite_value",
    )
    assert detail["safe_error_message"] == (
        "Row 3, column 'Glucose (g/L)': '1e+308' g/L is too large to convert to mg/L."
    )
    assert _read_back(client, ingest_env, run_id) == ({}, {})
