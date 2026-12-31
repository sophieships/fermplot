"""The profile library lists its entries and imports one as a proposed profile (#2051)."""

import json
import shutil

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.database import engine
from app.models.domain import MeasurementChannel
from app.services import profile_library
from tests.channel_rules_fixtures import rules_upload, source_state
from tests.delegated_fixtures import delegated as delegated
from tests.profile_library_fixtures import (
    CHIBIO,
    LIBRARY,
    VI_CELL_BLU,
    approve_library_profile,
    import_library_profile,
)
from tests.source_file_split_fixtures import _split
from tests.unit_resolution_support import keyed, mapping_for
from tests.upload_fixtures import (
    PLAIN_CSV,
    _ingest,
    _profile,
    _staged,
    other_session,
    other_workspace,
)
from tests.upload_fixtures import (
    previewing as previewing,
)
from tests.upload_fixtures import (
    profiling as profiling,
)

pytestmark = pytest.mark.integration

NOT_FOUND = (404, {"code": "not_found"})


def _skeleton(entry_id: str = CHIBIO) -> bytes:
    entry = profile_library.entry(entry_id)
    return (entry.directory / entry.entry.skeleton).read_bytes()


def _refusal(response):
    return response.status_code, response.json()["detail"]


def _approved_skeleton(client, headers, entry_id, before_approval=None):
    filename, content = profile_library.entry(entry_id).entry.skeleton, _skeleton(entry_id)
    staged_id, revision_id = approve_library_profile(
        client, headers, entry_id, filename, content, before_approval=before_approval
    )
    return staged_id, revision_id, filename, content


def test_an_entry_is_approved_and_ingested_on_its_own_skeleton(profiling, client):
    headers = profiling.session()

    def check_proposal(profile, revision):
        assert profile["name"] == "Chi.Bio, 40 columns"
        proposed = rules_upload(
            client, headers, revision["id"], _skeleton(), filename="skeleton.csv"
        )
        assert _refusal(proposed) == (
            409,
            {"code": "source_profile_revision_not_approved", "state": "proposed"},
        )

    _, revision_id, filename, content = _approved_skeleton(client, headers, CHIBIO, check_proposal)
    uploaded = rules_upload(client, headers, revision_id, content, filename=filename)
    assert uploaded.status_code == 202, uploaded.text
    _ingest()

    source = source_state(uploaded.json()["job_id"])
    assert source["job"] == ("completed", None, None)
    assert {
        name: source["mappings"][name] for name in ("media_temp", "od_setpoint", "heating_rate")
    } == {
        "media_temp": ("profile", "temperature", "C", False, None),
        "od_setpoint": ("profile", None, None, False, "setpoint"),
        "heating_rate": ("profile", None, None, False, "controller_output"),
    }
    assert source["channels"]["media_temp"] == 4
    assert {"od_setpoint", "heating_rate"} & set(source["channels"]) == set()
    with Session(engine) as db:
        named = db.execute(
            select(
                MeasurementChannel.column_name,
                MeasurementChannel.variable_display_name,
            ).where(MeasurementChannel.data_source_id == source["source_id"])
        ).all()
    assert named and all(column == shown for column, shown in named)


def test_dasgip_split_binds_each_vessels_channels(profiling, client):
    headers = profiling.session()
    vessels = ["FLSCN8_AOX1", "XUMP–"]
    staged_id, revision_id, _, _ = _approved_skeleton(client, headers, "dasgip-53-columns")
    split = _split(
        client,
        staged_id,
        [{"series": series, "new_run_name": series} for series in vessels],
        layout={"source_profile_revision_id": revision_id},
        headers=headers,
    )
    assert split.status_code == 202, split.text
    for _ in vessels:
        _ingest()

    split_id = split.json()["result"]["id"]
    outcome = client.get(f"/api/source-file-splits/{split_id}", headers=headers)
    assert outcome.status_code == 200, outcome.text
    assert [vessel["series"] for vessel in outcome.json()["series"]] == vessels
    for vessel in outcome.json()["series"]:
        series, source = vessel["series"], source_state(vessel["job_id"])
        airflow = f"Air flow rate  process value / FAir{series}.PV [sL/h]"
        expected = {
            f"pH process process value / pH{series}.PV [pH]": ("ph", "pH"),
            f"DO process value / DO{series}.PV [%DO]": ("do", "%"),
            f"Temperature process value / T{series}.PV [°C]": ("temperature", "C"),
            f"Stirrer process value / N{series}.PV [rpm]": ("agitation", "RPM"),
            airflow: ("airflow_lpm", None),
        }
        assert {column: source["mappings"].get(column) for column in expected} == {
            column: ("profile", metric, unit, False, None)
            for column, (metric, unit) in expected.items()
        }
        assert source["job"] == ("completed", None, None)
        assert mapping_for(source["run_id"], airflow).unit_resolution == "explicit_unresolved"


@pytest.mark.parametrize("entry_id", [CHIBIO, VI_CELL_BLU])
def test_a_series_selection_requires_a_samples_entry_with_a_series_key(profiling, client, entry_id):
    headers = profiling.session()
    staged_id = _staged(client, headers, "skeleton.csv", _skeleton(entry_id))

    refused = import_library_profile(
        client, headers, staged_id, entry_id, series={"select": "anything"}
    )

    assert _refusal(refused) == (
        422,
        {
            "code": "layout_profile_invalid",
            "message": "Only samples entries with a series key select a series",
        },
    )


def test_an_entry_this_catalogue_cannot_resolve_is_refused_whole(
    profiling, client, monkeypatch, tmp_path
):
    library = tmp_path / "library"
    shutil.copytree(profile_library.entry(CHIBIO).directory, library / "unresolved")
    document = json.loads((library / "unresolved" / "profile.json").read_text())
    document["channels"] = {
        "media_temp": {"action": "metric", "metric": "no_such_metric", "unit": "C"},
        "internal_air_temp": {"action": "metric", "metric": "temperature", "unit": "furlong"},
        "external_air_temp": {"action": "metric", "metric": "temperature", "unit": "g/L"},
        "od_measured": {"action": "metric", "metric": "temperature", "unit": "°C"},
        "od_setpoint": {"action": "ignore", "reason": "setpoint"},
    }
    (library / "unresolved" / "profile.json").write_text(json.dumps(document))
    monkeypatch.setattr(profile_library, "LIBRARY_ROOT", library)
    headers = profiling.session()
    staged_id = _staged(client, headers, "chibio.csv", _skeleton("unresolved"))

    refused = import_library_profile(client, headers, staged_id, "unresolved")

    assert _refusal(refused) == (
        422,
        {
            "code": "library_rules_unresolved",
            "rules": [
                {
                    "channel": "external_air_temp",
                    "field": "unit",
                    "value": "g/L",
                    "reason": "incompatible",
                },
                {
                    "channel": "internal_air_temp",
                    "field": "unit",
                    "value": "furlong",
                    "reason": "unknown",
                },
                {
                    "channel": "media_temp",
                    "field": "metric",
                    "value": "no_such_metric",
                    "reason": "unknown",
                },
            ],
        },
    )
    listed = client.get("/api/source-profiles", headers=headers)
    assert listed.json()["items"] == []


def test_a_second_import_of_an_entry_needs_a_name_of_its_own(profiling, client):
    headers = profiling.session()
    staged_id = _staged(client, headers, "chibio.csv", _skeleton())
    assert import_library_profile(client, headers, staged_id).status_code == 201

    again = import_library_profile(client, headers, staged_id)
    renamed = import_library_profile(client, headers, staged_id, name="Chi.Bio reactor 2")

    assert _refusal(again)[1]["code"] == "source_profile_name_taken"
    assert renamed.status_code == 201, renamed.text
    assert _profile(client, headers, renamed.json()["result"]["id"])["name"] == "Chi.Bio reactor 2"


def test_a_retry_after_its_entry_changed_is_refused_as_another_request(
    profiling, client, monkeypatch, tmp_path
):
    headers = keyed(profiling.session(), "library-import")
    staged_id = _staged(client, headers, "chibio.csv", _skeleton())
    body = {"source_file_id": staged_id, "timezone": "UTC"}
    first = client.post(f"{LIBRARY}/{CHIBIO}/import", json=body, headers=headers)
    assert first.status_code == 201, first.text
    library = tmp_path / "library"
    shutil.copytree(profile_library.entry(CHIBIO).directory, library / CHIBIO)
    document = json.loads((library / CHIBIO / "profile.json").read_text())
    document["channels"]["od_setpoint"]["reason"] = "controller_output"
    (library / CHIBIO / "profile.json").write_text(json.dumps(document))
    monkeypatch.setattr(profile_library, "LIBRARY_ROOT", library)

    retried = client.post(f"{LIBRARY}/{CHIBIO}/import", json=body, headers=headers)

    assert _refusal(retried) == (409, {"code": "idempotency_key_mismatch"})


@pytest.mark.core
def test_another_workspaces_staged_file_and_an_unknown_entry_are_not_found(
    profiling, client, monkeypatch
):
    owner = profiling.session()
    owners_file = _staged(client, owner, "chibio.csv", _skeleton())
    other_workspace()
    stranger = other_session()
    own_file = _staged(client, stranger, "own.csv", PLAIN_CSV)

    assert _refusal(import_library_profile(client, stranger, owners_file)) == NOT_FOUND
    assert (
        _refusal(import_library_profile(client, stranger, own_file, "no-such-entry")) == NOT_FOUND
    )
    assert client.get("/api/source-profiles", headers=stranger).json()["items"] == []


def test_a_viewer_lists_the_library_and_cannot_import_from_it(profiling, client):
    viewer = profiling.session("profile-viewer@fermplot.local")
    channels = json.loads((profile_library.entry(CHIBIO).directory / "profile.json").read_text())

    listed = client.get(LIBRARY, headers=viewer)
    window = client.get(LIBRARY, params={"limit": 1, "offset": 1}, headers=viewer)
    refused = import_library_profile(client, viewer, "00000000-0000-4000-8000-000000000001")

    assert listed.status_code == 200, listed.text
    chibio = next(item for item in listed.json()["entries"] if item["id"] == CHIBIO)
    assert (chibio["software"], chibio["container"], chibio["target"], chibio["channel_count"]) == (
        "Chi.Bio",
        "delimited",
        "timeseries",
        len(channels["channels"]),
    )
    samples = next(item for item in listed.json()["entries"] if item["id"] == VI_CELL_BLU)
    assert (samples["target"], samples["channel_count"]) == ("samples", 0)
    assert window.json() == {
        "entries": listed.json()["entries"][1:2],
        "total": listed.json()["total"],
        "limit": 1,
        "offset": 1,
    }
    assert _refusal(refused) == (403, {"code": "workspace_permission_denied"})


@pytest.mark.parametrize("entry", profile_library.entries(), ids=lambda item: item.id)
def test_inspection_recognizes_each_library_example(profiling, client, entry):
    headers = profiling.session()
    staged = _staged(client, headers, entry.entry.skeleton, _skeleton(entry.id))
    inspection = client.get(f"/api/source-files/{staged}/inspection", headers=headers).json()
    exact = [match for match in inspection["library"] if match["exact"]]
    assert [match["id"] for match in exact] == [entry.id]
    assert exact[0]["draft"]["source_file_id"] == staged


def test_changed_columns_only_offer_a_library_draft(profiling, client):
    headers = profiling.session()
    data = _skeleton().replace(b"media_temp", b"new_probe")
    staged = _staged(client, headers, "export.csv", data)
    inspection = client.get(f"/api/source-files/{staged}/inspection", headers=headers).json()
    match = inspection["library"][0]
    assert not match["exact"]
    assert "Missing column media_temp" in match["changes"]


def test_vessels_include_the_rows_after_the_inspection_sample(profiling, client):
    headers = profiling.session()
    data = b"Time (h),Reactor,pH\n" + b"1,R1,7\n" * 25 + b"2,R2,7\n"
    staged = _staged(client, headers, "samples.csv", data)
    inspection = client.get(f"/api/source-files/{staged}/inspection", headers=headers).json()
    assert inspection["vessels"] == ["R1", "R2"]


@pytest.mark.parametrize("label", ["Bioreactor", "Fermenter", "Vessel No.", "Tank", "Ferm", "Unit"])
def test_reactor_headers_and_unmapped_time_series(profiling, client, label):
    headers = profiling.session()
    data = f"Time (h),{label},UnmappedXYZ\n1,R1,7\n2,R2,8\n".encode()
    staged = _staged(client, headers, "R1.csv", data)
    inspection = client.get(f"/api/source-files/{staged}/inspection", headers=headers).json()
    assert inspection["vessels"] == ["R1", "R2"]
    assert inspection["has_resolved_metric"] is False


@pytest.mark.parametrize(
    ("data", "accepted"),
    [
        (b"Time (h),pH\n0,7.0\n1,7.1\n", ["timeseries"]),
        (b"Time (h),Fluorimeter 2 (RFU)\n0,47\n", ["timeseries"]),
        (b"well,OD\nA1,0.1\nB1,0.2\n", ["assay"]),
        (b"Sample ID,Elapsed time (h),OD600,Glucose (g/L)\nA,0,1,5\nB,4,2,3\n", []),
        (b"Time (h);pH\n0;7.0\n1;7.1\n", []),
        (b"Time (h),pH,note\n0,7.0,\xb0C\n1,7.1,ok\n", []),
        (b"sample_code,sample_time_hours,analyte,value,unit\ns1,0,Glucose,5,g/L\n", ["assay"]),
        (b"sample_code,sample_time_hours,analyte,value,unit\ns1,0,Glucose,invalid,g/L\n", []),
    ],
)
def test_inspection_checks_the_whole_file_with_the_plain_reader(profiling, client, data, accepted):
    headers = profiling.session()
    staged = _staged(client, headers, "export.csv", data)
    inspection = client.get(f"/api/source-files/{staged}/inspection", headers=headers).json()
    assert inspection.get("accepted_readers", []) == accepted
