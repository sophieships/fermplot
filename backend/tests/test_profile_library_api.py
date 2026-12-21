"""The profile library lists its entries and imports one as a proposed profile (#2051)."""

import json
import shutil
from datetime import datetime

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.database import engine
from app.models.domain import Measurement, MeasurementNormalized, MeasurementRaw
from app.services import profile_library
from tests.channel_rules_fixtures import rules_upload, source_state
from tests.delegated_fixtures import _bearer, _mint
from tests.delegated_fixtures import delegated as delegated
from tests.profile_library_fixtures import (
    CHIBIO,
    LIBRARY,
    VI_CELL_BLU,
    approve_library_profile,
    import_library_profile,
    skeleton_layout,
)
from tests.source_file_split_fixtures import _split
from tests.unit_resolution_support import keyed, mapping_for
from tests.upload_fixtures import (
    PLAIN_CSV,
    _approved_revision,
    _ingest,
    _plain_upload,
    _profile,
    _staged,
    metric_rule,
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


def _approved_skeleton(client, headers, entry_id):
    entry = profile_library.entry(entry_id)
    filename = entry.entry.skeleton
    content = _skeleton(entry_id)
    layout = skeleton_layout(content, entry.profile.layout)

    def check_proposal(profile, revision):
        assert profile["name"] == "Chi.Bio, 40 columns"
        proposed = rules_upload(client, headers, revision["id"], content, filename=filename)
        assert _refusal(proposed) == (
            409,
            {"code": "source_profile_revision_not_approved", "state": "proposed"},
        )

    staged_id, revision_id = approve_library_profile(
        client,
        headers,
        entry_id,
        filename,
        content,
        series=layout.series.select if layout.target == "samples" and layout.series else None,
        before_approval=check_proposal if entry_id == CHIBIO else None,
    )
    return staged_id, revision_id, filename, content


def _assert_sample_records(client, headers, run_id, entry):
    expected = json.loads((entry.directory / "records.json").read_text())
    samples = client.get(f"/api/runs/{run_id}/samples", headers=headers)
    results = client.get(f"/api/runs/{run_id}/assay-results", headers=headers)
    assert samples.status_code == results.status_code == 200
    by_id = {sample["id"]: sample for sample in samples.json()["samples"]}
    assert {
        sample["sample_code"]: datetime.fromisoformat(sample["sample_ts_utc"])
        for sample in by_id.values()
    } == {
        code: datetime.fromisoformat(timestamp)
        for code, (timestamp, _) in expected["samples"].items()
    }
    assert {
        (by_id[row["sample_id"]]["sample_code"], row["metric_code"], row["value_numeric"])
        for row in results.json()["assay_results"]
    } == {(code, metric, value) for _, code, metric, value, _, _ in expected["assay_results"]}


@pytest.mark.parametrize("entry_id", [entry.id for entry in profile_library.entries()])
def test_every_entry_is_approved_and_ingested_on_its_own_skeleton(profiling, client, entry_id):
    headers = profiling.session()
    _, revision_id, filename, content = _approved_skeleton(client, headers, entry_id)
    entry = profile_library.entry(entry_id)
    target = entry.profile.layout.target
    uploaded = _plain_upload(
        client,
        headers=keyed(headers),
        content=content,
        filename=filename,
        source_profile_revision_id=revision_id,
        file_kind="assay" if target == "samples" else "timeseries",
    )
    assert uploaded.status_code == 202, uploaded.text
    _ingest()

    source = source_state(uploaded.json()["job_id"])
    assert source["job"] == ("completed", None, None)
    if target == "samples":
        _assert_sample_records(client, headers, source["run_id"], entry)
        return
    assert source["rows"]["raw"]
    assert source["mappings"]
    if entry_id != CHIBIO:
        return

    assert {
        name: source["mappings"][name] for name in ("media_temp", "od_setpoint", "heating_rate")
    } == {
        "media_temp": ("profile", "temperature", "C", False, None),
        "od_setpoint": ("profile", None, None, False, "setpoint"),
        "heating_rate": ("profile", None, None, False, "controller_output"),
    }
    assert source["rows"]["curated"]["media_temp"] == 4
    assert {"od_setpoint", "heating_rate"} & set(source["rows"]["normalized"]) == set()
    with Session(engine) as db:
        named = db.execute(
            select(
                MeasurementRaw.column_name,
                Measurement.measurement_metadata["variable_display_name"].astext,
            )
            .join(
                MeasurementNormalized, MeasurementNormalized.raw_measurement_id == MeasurementRaw.id
            )
            .join(Measurement, Measurement.normalized_measurement_id == MeasurementNormalized.id)
            .where(MeasurementRaw.data_source_id == source["source_id"])
        ).all()
    assert named and all(column == shown for column, shown in named)


def test_only_the_checked_dasgip_mapping_reuses_its_abbreviated_vessel_headers(profiling, client):
    headers = profiling.session()
    example, revision, filename, content = _approved_skeleton(client, headers, "dasgip-53-columns")
    changed = profile_library.entry("dasgip-53-columns").profile.layout.model_dump(mode="json")
    changed["columns"][2]["series"], changed["columns"][3]["series"] = "MUTs", "FLSCN8_AOX1"
    _, edited = _approved_revision(
        client,
        headers,
        example,
        changed,
        name="Edited assignments",
        channels={"pH process process value / pHFLSCN11.PV [pH]": metric_rule("ph", "pH")},
    )
    later = _staged(client, headers, filename, content + b"\n")
    inspected = client.get(f"/api/source-files/{later}/inspection", headers=headers)
    assert {
        row["profile"]["revision"]["id"]: row["kind"] for row in inspected.json()["matches"]
    } == {revision: "exact", edited: "series_review"}
    uploaded = _plain_upload(
        client,
        headers=keyed(headers),
        content=content + b"\n",
        filename=filename,
        source_profile_revision_id=revision,
    )
    assert uploaded.status_code == 202, uploaded.text
    _ingest()
    assert source_state(uploaded.json()["job_id"])["job"] == ("completed", None, None)


@pytest.mark.parametrize("series", ["FLSCN11", "FLSCN8_AOX1", "MUTs", "XUMP–"])
def test_dasgip_split_binds_each_vessels_channels(profiling, client, series):
    headers = profiling.session()
    staged_id, revision_id, _, _ = _approved_skeleton(client, headers, "dasgip-53-columns")
    split = _split(
        client,
        staged_id,
        [{"series": series, "new_run_name": series}],
        layout={"source_profile_revision_id": revision_id},
        headers=headers,
    )
    assert split.status_code == 202, split.text
    _ingest()

    split_id = split.json()["result"]["id"]
    outcome = client.get(f"/api/source-file-splits/{split_id}", headers=headers)
    assert outcome.status_code == 200, outcome.text
    (vessel,) = outcome.json()["series"]
    assert vessel["series"] == series
    source = source_state(vessel["job_id"])
    airflow = f"Air flow rate  process value / FAir{series}.PV [sL/h]"
    expected = {
        f"pH process process value / pH{series}.PV [pH]": ("profile", "ph", "pH", False, None),
        f"DO process value / DO{series}.PV [%DO]": ("profile", "do", "%", False, None),
        f"Temperature process value / T{series}.PV [°C]": (
            "profile",
            "temperature",
            "C",
            False,
            None,
        ),
        f"Stirrer process value / N{series}.PV [rpm]": ("profile", "agitation", "RPM", False, None),
        airflow: ("profile", "airflow_lpm", None, False, None),
    }
    assert {column: source["mappings"].get(column) for column in expected} == expected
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


def test_a_delegated_credential_reaches_no_library_route(delegated):
    client, _ = delegated
    secret, _ = _mint(client, role_ceiling="scientist")
    headers = keyed(_bearer(secret))

    for response in (
        client.get(LIBRARY, headers=headers),
        client.post(f"{LIBRARY}/{CHIBIO}/import", headers=headers),
    ):
        assert _refusal(response) == (403, {"code": "delegated_route_denied"})
