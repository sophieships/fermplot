"""A published comparison can be recomputed from the workspace export alone."""

import csv
import io
import json
import zipfile
from collections import defaultdict
from datetime import datetime
from hashlib import sha256
from statistics import mean, stdev
from uuid import uuid4

import pytest

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.portable.fermplot.workspace_bundle import verify_workspace_bundle
from tests.artifact_fixtures import _timeseries_spec
from tests.artifact_fixtures import series_study as series_study
from tests.report_publication_fixtures import _artifact
from tests.test_compare_capture_api import _record_shift
from tests.test_timeseries_conditions import _assign, _condition_cells, _publish_chart
from tests.test_workspace_export_complete_api import _export_admin_client

pytestmark = pytest.mark.integration

SPIKE = 900.0
CONTROL = (1.0, 3.0, 5.0)
FIRST_REPLICATE = (2.0, 6.0, 10.0)
SPIKED_REPLICATE = (4.0, 10.0, SPIKE, 12.0)


def _curate(study, path, body):
    response = study.client.post(
        f"/api/curation/{path}",
        headers={"Idempotency-Key": str(uuid4())},
        json={"change_reason": "data_curation", **body},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _mark_spike_invalid(study, run_id):
    listing = study.client.get("/api/data/normalized", params={"run_id": str(run_id)})
    assert listing.status_code == 200, listing.text
    [spike] = [row for row in listing.json()["measurements"] if row["value_numeric"] == SPIKE]
    point = {key: spike[key] for key in ("data_source_id", "column_name", "row_index")}
    return _curate(
        study, "measurements/mark-invalid", {"points": [point], "reason": "Probe spike at feed"}
    )


def _compare(study):
    response = study.client.post(
        "/api/runs/compare",
        json={
            "series_representation": "acquisition-v2",
            "group_by": "treatment",
            "run_ids": list(map(str, study.run_ids)),
            "event_anchor_kind": "temperature_shift",
            "occurrence": "first",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _displayed(compared):
    """Return the drawn ``{setpoint: {hour: (n, mean, sd)}}``, without the empty grid hours."""
    [grid] = compared["treatment_grids"]
    setpoints = {
        item["id"]: float(item["factor_values"][0]["value_numeric"])
        for item in compared["treatments"]
    }
    return {
        setpoints[line["treatment_id"]]: {
            hour: (n, average, spread)
            for hour, n, average, spread in zip(
                grid["times"], line["n"], line["mean"], line["sd"], strict=True
            )
            if n
        }
        for line in compared["treatment_series"]
    }


def _export(study, api_client, principal_factory, path):
    """Download the workspace as its admin, then return the client to the scientist."""
    admin = _export_admin_client(api_client, principal_factory)
    response = admin.get(
        "/api/workspace-export", headers={"X-Workspace-ID": str(DEVELOPMENT_SANDBOX_ID)}
    )
    api_client(principal=study.actor, client=study.client)
    assert response.status_code == 200, response.text
    path.write_bytes(response.content)
    report = verify_workspace_bundle(path)
    assert report.ok, report.errors
    return zipfile.ZipFile(path)


def _json(archive, member):
    return json.loads(archive.read(member))


def _csv(archive, member):
    return list(csv.DictReader(io.StringIO(archive.read(member).decode(), newline="")))


def _published_evidence(archive, publication_id):
    """Follow the edition's pin to its materialization, rehashing the evidence it names."""
    report = _json(archive, f"reports/{publication_id}/report.json")
    [pin] = report["items"]
    artifact = _json(archive, f"artifacts/{pin['artifact_id']}/artifact.json")
    [saved] = [
        row for row in artifact["materializations"] if row["id"] == pin["materialization_id"]
    ]
    canonical = json.dumps(
        {"profile": "artifact-canonical-json-1", "payload": saved["payload"]},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    assert sha256(canonical.encode()).hexdigest() == saved["payload_hash"] == pin["payload_hash"]
    return report, saved


def _exported_readings(archive, evidence):
    """Place every exported reading of the published series on the hours since its anchor."""
    anchors = {
        item["run_id"]: item["event_id"]
        for item in evidence["compare_capture"]["event_alignment"]["anchors"]
    }
    readings = []
    for series in evidence["series"]:
        run_id, descriptor = series["run_id"], series["descriptor"]
        [event] = [
            row
            for row in _csv(archive, f"runs/{run_id}/events.csv")
            if row["id"] == anchors[run_id]
        ]
        [exported] = [
            row
            for row in _csv(archive, f"runs/{run_id}/series.csv")
            if row["acquisition_id"] == descriptor["acquisition"]["id"]
        ]
        native = json.loads(exported["series_descriptor"])
        assert (native["metric_id"], native["metric_version"], native["unit_id"]) == (
            descriptor["metric_id"],
            descriptor["metric_version"],
            descriptor["unit_id"],
        )
        assert native["view"]["frame"] == "run_relative"
        origin = datetime.fromisoformat(native["view"]["run_origin_ts_utc"])
        shift = (datetime.fromisoformat(event["event_ts_utc"]) - origin).total_seconds() / 3600
        for row in _csv(archive, f"runs/{run_id}/timeseries.csv"):
            if row["series_key"] == exported["series_key"]:
                assert row["unit"] == exported["unit"] == series["unit"] == "g/L-report"
                assert row["ineligibility_reason"] == ""
                readings.append(
                    {
                        "run_id": run_id,
                        "setpoint": series["run_condition"]["order"][0],
                        "hour": float(row["time_hours"]) - shift,
                        "value": float(row["value"]),
                        "quality": row["quality"],
                    }
                )
    return readings


def _frozen_readings(evidence):
    return [
        {
            "run_id": series["run_id"],
            "setpoint": series["run_condition"]["order"][0],
            "hour": hour,
            "value": value,
        }
        for series in evidence["series"]
        for hour, value in zip(series["times"], series["values"], strict=True)
    ]


def _observations(readings):
    return sorted((row["run_id"], row["hour"], row["value"]) for row in readings)


def _statistics(readings):
    cells = defaultdict(lambda: defaultdict(list))
    for reading in readings:
        cells[reading["setpoint"]][reading["hour"]].append(reading["value"])
    return {
        setpoint: {
            hour: (len(values), mean(values), stdev(values) if len(values) > 1 else None)
            for hour, values in hours.items()
        }
        for setpoint, hours in cells.items()
    }


def _approx(statistics):
    return {
        setpoint: {hour: pytest.approx(cell) for hour, cell in hours.items()}
        for setpoint, hours in statistics.items()
    }


@pytest.mark.parametrize(
    "series_study", [(CONTROL, FIRST_REPLICATE, SPIKED_REPLICATE)], indirect=True
)
def test_a_published_comparison_replays_from_the_export_and_outlives_a_later_edit(
    series_study, api_client, principal_factory, monkeypatch, tmp_path
):
    monkeypatch.setenv("FEATURE_REPORTS_ENABLED", "true")
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    study = series_study
    control, first, spiked = map(str, study.run_ids)
    _assign(study, _condition_cells(study, "Setpoint", ["1", "2", "2"]))
    for run_id, hour in ((control, 1), (first, 1), (spiked, 2)):
        _record_shift(study, run_id, hour)
    curated = _mark_spike_invalid(study, spiked)

    compared = _compare(study)
    displayed = _displayed(compared)
    assert compared["alignment"]["interpolation"] == "linear_bracketed"
    assert compared["quality_filter"] == ["good", "suspect"]
    assert [
        (row["run_id"], row["quality"], row["count"]) for row in compared["quality_exclusions"]
    ] == [(spiked, "bad", 1)]
    assert displayed == _approx(
        {
            1: {-1: (1, 1, None), 0: (1, 3, None), 1: (1, 5, None)},
            2: {
                -2: (1, 4, None),
                -1: (2, 6, 32**0.5),
                0: (1, 6, None),
                1: (2, 11, 2**0.5),
            },
        }
    )

    # The capture pins the inputs of the treatment view; the saved chart holds its member runs.
    capture = {
        key: compared[key] for key in ("input_revisions", "catalog_fingerprint", "event_alignment")
    }
    spec = _timeseries_spec(study, event_anchor_kind="temperature_shift", occurrence="first")
    chart, saved = _artifact(study, {**spec, "compare_capture": capture})
    publication_id = _publish_chart(study, chart, saved)

    with _export(study, api_client, principal_factory, tmp_path / "published.zip") as archive:
        report, frozen = _published_evidence(archive, publication_id)
        evidence = frozen["payload"]
        assert frozen["id"] == saved["id"]
        assert evidence["compare_capture"] == capture
        assert evidence["quality_filter"] == compared["quality_filter"]
        assert (evidence["reduction_algorithm"], evidence["reduction_version"]) == (
            frozen["input_manifest"]["reduction_algorithm"],
            frozen["input_manifest"]["reduction_version"],
        )
        assert [
            (row["run_id"], row["original_point_count"], row["retained_point_count"])
            for row in evidence["series"]
        ] == [(run_id, 3, 3) for run_id in (control, first, spiked)]
        pinned = {row["run_id"]: row["data_revision"] for row in capture["input_revisions"]}
        assert pinned == {
            run_id: _json(archive, f"runs/{run_id}/run.json")["data_revision"]
            for run_id in (control, first, spiked)
        }

        readings = _exported_readings(archive, evidence)
        contributing = [row for row in readings if row["quality"] in evidence["quality_filter"]]
        [excluded] = [row for row in readings if row not in contributing]
        assert (excluded["run_id"], excluded["hour"], excluded["value"], excluded["quality"]) == (
            spiked,
            0,
            SPIKE,
            "bad",
        )
        [action] = _json(archive, f"runs/{spiked}/curation_actions.json")
        assert (action["id"], action["reason"]) == (curated["id"], "Probe spike at feed")
        assert _observations(contributing) == _observations(_frozen_readings(evidence))
        assert _statistics(contributing) == _approx(displayed)
        assert _statistics(_frozen_readings(evidence)) == _approx(displayed)

    _curate(study, f"actions/{curated['id']}/reverse", {"reason": "Spike confirmed by assay"})
    revised = _displayed(_compare(study))
    assert revised[2][0] == pytest.approx((2, 453, 894 / 2**0.5))

    with _export(study, api_client, principal_factory, tmp_path / "revised.zip") as archive:
        later_report, later_frozen = _published_evidence(archive, publication_id)
        assert (later_report, later_frozen) == (report, frozen)
        later_readings = _exported_readings(archive, evidence)
        assert {row["quality"] for row in later_readings} == {"good"}
        assert _statistics(later_readings) == _approx(revised)
        assert _statistics(_frozen_readings(later_frozen["payload"])) == _approx(displayed)
        live = _json(archive, f"runs/{spiked}/run.json")["data_revision"]
        assert int(live) > int(pinned[spiked])
