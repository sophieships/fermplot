"""Gas-flow review and reprocessing under the Infors and DASGIP library profiles."""

import pytest

from app.services import profile_library
from tests.channel_rules_fixtures import rules_upload, source_state
from tests.profile_library_fixtures import import_library_profile
from tests.unit_resolution_support import (
    GAS_UNITS,
    adopt_default_units,
    choose_mapping_and_reprocess,
    mapping_for,
    normalized_rows,
    reprocess_ingestion,
    stored_unit_values,
    unit_evidence,
)
from tests.upload_fixtures import _decide, _ingest, _profile, _staged
from tests.upload_fixtures import previewing as previewing
from tests.upload_fixtures import profiling as profiling

pytestmark = pytest.mark.integration


@pytest.fixture
def library_catalog(profiling):
    adopt_default_units(GAS_UNITS)
    return profiling


def _library_proposal(client, headers, entry_id):
    found = profile_library.entry(entry_id)
    filename = found.entry.skeleton
    content = (found.directory / filename).read_bytes()
    staged_id = _staged(client, headers, filename, content)
    imported = import_library_profile(client, headers, staged_id, entry_id)
    assert imported.status_code == 201, imported.text
    profile_id = imported.json()["result"]["id"]
    revision = _profile(client, headers, profile_id)["revisions"][0]
    return filename, content, staged_id, profile_id, revision


def _approved_upload(client, headers, entry_id):
    filename, content, staged_id, profile_id, revision = _library_proposal(
        client, headers, entry_id
    )
    approved = _decide(
        client,
        headers,
        profile_id,
        revision["id"],
        preview_digest=revision["preview_digest"],
        source_file_id=staged_id,
    )
    assert approved.status_code == 200, approved.text
    uploaded = rules_upload(client, headers, revision["id"], content, filename=filename)
    assert uploaded.status_code == 202, uploaded.text
    _ingest()
    source = source_state(uploaded.json()["job_id"])
    assert source["job"] == ("completed", None, None)
    return source


@pytest.mark.parametrize(
    ("entry_id", "column", "metric", "reported_unit"),
    [
        ("infors-labfors-20-columns", "OPC_O2_in [l/min]", "o2_flow", "l/min"),
        ("dasgip-99-columns", "FO22.PV [sL/h]", "o2_flow", "sL/h"),
        ("dasgip-99-columns", "FO22.SP [sL/h]", "o2_flow_setpoint", "sL/h"),
        ("dasgip-99-columns", "FCO22.PV [sL/h]", "co2_flow", "sL/h"),
        ("dasgip-99-columns", "FCO22.SP [sL/h]", "co2_flow_setpoint", "sL/h"),
        (
            "dasgip-53-columns",
            "Air flow rate  process value / FAirFLSCN11.PV [sL/h]",
            "airflow_lpm",
            "sL/h",
        ),
    ],
)
def test_library_preview_leaves_a_metric_only_gas_flow_unit_for_review(
    profiling, client, entry_id, column, metric, reported_unit
):
    headers = profiling.session()
    _, _, staged_id, profile_id, revision = _library_proposal(client, headers, entry_id)
    pinned = client.get(
        f"/api/source-profiles/{profile_id}/revisions/{revision['id']}", headers=headers
    )
    assert pinned.status_code == 200, pinned.text
    document = pinned.json()
    preview = client.post(
        f"/api/source-files/{staged_id}/preview",
        json={
            "layout_profile": document["layout"],
            "timezone": "UTC",
            "channels": document["channels"],
        },
        headers=headers,
    )
    assert preview.status_code == 200, preview.text
    series = next(row for row in preview.json()["series"] if row["channel"] == column)
    binding = series["binding"]
    assert (binding["metric"]["code"], binding["method"], binding["unit_resolution"]) == (
        metric,
        "profile",
        "explicit_unresolved",
    )
    assert (series["unit_symbol"], binding["unit"], series["withheld"]) == (
        reported_unit,
        None,
        "reported_unit_unresolved",
    )


def test_infors_metric_only_airflow_offers_minute_references_in_mapping_review(
    library_catalog, client
):
    headers = library_catalog.session()
    source = _approved_upload(client, headers, "infors-labfors-20-columns")
    assert source["mappings"]["OPC_AgitatorSpeed [rpm]"] == (
        "profile",
        "agitation",
        "RPM",
        False,
        None,
    )
    assert source["mappings"]["OPC_Temperature [Celsius]"] == (
        "profile",
        "temperature",
        "C",
        False,
        None,
    )
    response = client.get(
        f"/api/data-sources/{source['source_id']}/metric-mappings", headers=headers
    )
    assert response.status_code == 200, response.text
    air = next(
        row
        for row in response.json()["mappings"]
        if row["original_column"] == "OPC_AIR_in [Nl/min]"
    )
    assert (
        air["current_metric"]["code"],
        air["resolution_method"],
        air["unit_symbol_raw"],
        air["unit_resolution"],
        air["unit"],
    ) == ("airflow_lpm", "profile", "Nl/min", "explicit_unresolved", None)
    units = client.get("/api/units", headers=headers)
    assert units.status_code == 200, units.text
    admitted = set(air["admissible_unit_ids"])
    assert {"NL/min 0°C 1 atm", "SL/min 20°C 1 atm"} <= {
        unit["symbol"] for unit in units.json() if unit["id"] in admitted
    }


def test_dasgip_measured_flow_keeps_the_operator_reference_across_two_reprocesses(
    library_catalog, client
):
    headers = library_catalog.session()
    source = _approved_upload(client, headers, "dasgip-99-columns")
    assert source["mappings"]["DO2.PV [%DO]"] == ("profile", "do", "%", False, None)
    run_id, source_id = source["run_id"], source["source_id"]
    measured, setpoint = "FAir2.PV [sL/h]", "FAir2.SP [sL/h]"
    assert source["mappings"][measured] == ("profile", "airflow_lpm", None, False, None)
    assert source["mappings"][setpoint] == ("profile", "airflow_setpoint", None, False, None)
    assert mapping_for(run_id, setpoint).unit_resolution == "explicit_unresolved"
    assert mapping_for(run_id, measured).unit_resolution == "explicit_unresolved"

    api_key = library_catalog.api_key()["X-Api-Key"]
    choose_mapping_and_reprocess(
        client, api_key, run_id, measured, source_id, {"unit_symbol": "SL/h 20°C 1 atm"}
    )
    units, flows = stored_unit_values(run_id, "airflow_lpm")
    assert units == {"mol/h"}
    assert flows[:2] == pytest.approx([0.29099837838820314, 0.29099837838820314], rel=1e-9)
    assert mapping_for(run_id, measured).unit_origin == "mapping"

    reprocess_ingestion(client, api_key, source_id)

    units, flows = stored_unit_values(run_id, "airflow_lpm")
    assert units == {"mol/h"}
    assert flows[:2] == pytest.approx([0.29099837838820314, 0.29099837838820314], rel=1e-9)
    assert mapping_for(run_id, measured).unit_origin == "mapping"
    assert {unit_evidence(row)["unit_origin"] for row in normalized_rows(run_id, measured)} == {
        "mapping"
    }
