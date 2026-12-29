"""The Quality tab's reads and the curation writes made from its rows."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from app.db.database import SessionLocal
from app.models.domain import CurationAction, MeasurementType
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    create_run,
    ingest,
    keyed,
    mapping_for,
    prepare_ingest_env,
)


def _point(row: dict) -> dict:
    return {key: row[key] for key in ("data_source_id", "column_name", "row_index")}


def _edit(row: dict, value: float) -> dict:
    """Return the value edit of a listed row, with the metric and unit the listing gave."""
    return {
        "point": _point(row),
        "measurement_type_id": row["measurement_type_id"],
        "unit": row["unit"],
        "reason": "Transcription error",
        "value_numeric": value,
        "change_reason": "correction",
    }


@pytest.mark.integration
def test_quality_tab_keeps_readings_visible_for_a_deactivated_metric(
    requires_postgres, client, monkeypatch, tmp_path
):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    run_id = create_run("Quality review after metric deactivation")
    ingest(
        client,
        auth,
        "retired-glucose.csv",
        "Time (h),Glucose (g/L)\n0,13.0\n2,15.0\n",
        run_id,
    )
    metric_id = mapping_for(run_id, "Glucose (g/L)").measurement_type_id
    with SessionLocal() as db:
        metric = db.get_one(MeasurementType, metric_id)
        metric.is_active = False
        metric.is_reviewed = False
        db.commit()

    listing = client.get(
        "/api/data/normalized",
        params={"run_id": run_id, "measurement_type_id": str(metric_id)},
        headers={"Authorization": auth},
    )
    assert listing.status_code == 200, listing.text
    assert [
        (row["variable_name"], row["value_numeric"]) for row in listing.json()["measurements"]
    ] == [("glucose", 13.0), ("glucose", 15.0)]


@pytest.mark.integration
def test_quality_tab_rows_are_accepted_as_curation_targets(
    requires_postgres, client, monkeypatch, tmp_path
):
    """The rows the Quality tab lists carry the address its curation writes need (#1275)."""
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    headers = {"Authorization": auth}
    run_id = create_run("Quality tab curation targets")
    ingest(
        client,
        auth,
        "quality-tab-targets.csv",
        "Time (h),Glucose (g/L),pH (furlongs)\n0,13.0,1\n2,15.0,2\n",
        run_id,
    )

    listing = client.get("/api/data/normalized", params={"run_id": run_id}, headers=headers)
    assert listing.status_code == 200, listing.text
    rows = listing.json()["measurements"]
    glucose = sorted(
        (row for row in rows if row["column_name"] == "Glucose (g/L)"),
        key=lambda row: row["time_hours"],
    )
    assert [(row["row_index"], row["time_hours"], row["value_numeric"]) for row in glucose] == [
        (0, 0.0, 13.0),
        (1, 2.0, 15.0),
    ]
    assert {row["column_name"] for row in rows} == {"Glucose (g/L)"}

    suspect = client.post(
        "/api/curation/measurements/mark-suspect",
        json={
            "points": [_point(glucose[0])],
            "reason": "Probe drift",
            "change_reason": "data_curation",
        },
        headers=keyed(headers),
    )
    assert suspect.status_code == 200, suspect.text
    edit = client.post(
        "/api/curation/measurements/edit-value",
        json=_edit(glucose[1], 14.5),
        headers=keyed(headers),
    )
    assert edit.status_code == 200, edit.text

    history = client.get(f"/api/runs/{run_id}/curation-actions", headers=headers)
    assert history.status_code == 200, history.text
    assert sorted(
        (action["action_type"], action["affected_count"], action["target_identity"][0]["primary"])
        for action in history.json()["actions"]
    ) == [
        ("edit_value", 1, _point(glucose[1])),
        ("mark_suspect", 1, _point(glucose[0])),
    ]
    plotted = client.get(
        f"/api/runs/{run_id}/data",
        params={"series_representation": "acquisition-v2", "max_points": 100},
        headers=headers,
    )
    assert plotted.status_code == 200, plotted.text
    (series,) = plotted.json()["variables"]
    assert (series["values"], series["qualities"]) == ([13.0, 14.5], ["suspect", "good"])


@pytest.mark.integration
def test_quality_tab_rows_show_the_curated_value_and_quality_after_an_edit(
    requires_postgres, client, monkeypatch, tmp_path
):
    """A curated edit shows on the Quality tab listing beside the stored value (#1286)."""
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    headers = {"Authorization": auth}
    run_id = create_run("Quality tab curated values")
    ingest(
        client,
        auth,
        "quality-tab-curated.csv",
        "Time (h),Glucose (g/L),pH (furlongs)\n0,13.0,1\n2,15.0,2\n",
        run_id,
    )

    def listing():
        response = client.get("/api/data/normalized", params={"run_id": run_id}, headers=headers)
        assert response.status_code == 200, response.text
        return response.json()["measurements"]

    glucose_before = sorted(listing(), key=lambda row: row["time_hours"])
    edited = _point(glucose_before[0])
    suspect = client.post(
        "/api/curation/measurements/mark-suspect",
        json={"points": [edited], "reason": "Probe drift", "change_reason": "data_curation"},
        headers=keyed(headers),
    )
    assert suspect.status_code == 200, suspect.text
    edit = client.post(
        "/api/curation/measurements/edit-value",
        json=_edit(glucose_before[0], 12.5),
        headers=keyed(headers),
    )
    assert edit.status_code == 200, edit.text

    glucose = sorted(listing(), key=lambda row: row["time_hours"])
    assert [
        (
            row["time_hours"],
            row["value_numeric"],
            row["quality"],
            row["curated_value_numeric"],
            row["curated_quality"],
        )
        for row in glucose
    ] == [
        (0.0, 13.0, "good", 12.5, "suspect"),
        (2.0, 15.0, "good", 15.0, "good"),
    ]


@pytest.mark.integration
def test_quality_tab_lists_advisory_pH_flags_and_excludes_impossible_glucose_from_good(
    requires_postgres, client, monkeypatch, tmp_path
):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    run_id = create_run("Advisory quality")
    readings = "Time (h),pH,Glucose (g/L)\n"
    readings += "".join(f"{hour},7.00,{value}\n" for hour, value in enumerate([-0.2] + [2] * 49))
    ingest(client, auth, "quality-setpoint.csv", readings, run_id)

    for quality, code, rule, values in (
        ("good", "ph", "flatline", [7.0] * 50),
        ("suspect", "glucose", "impossible", [-0.2]),
    ):
        metric_id = mapping_for(
            run_id, {"ph": "pH", "glucose": "Glucose (g/L)"}[code]
        ).measurement_type_id
        response = client.get(
            "/api/data/normalized",
            params={"run_id": run_id, "quality": quality, "measurement_type_id": str(metric_id)},
            headers={"Authorization": auth},
        )
        assert response.status_code == 200, response.text
        assert [
            (
                row["value_numeric"],
                row["quality"],
                [flag["rule"] for flag in row["validation_flags"]],
            )
            for row in response.json()["measurements"]
        ] == [(value, quality, [rule]) for value in values]


@pytest.mark.integration
def test_quality_tab_rows_carry_what_ingestion_found_and_filter_on_the_curated_quality(
    requires_postgres, client, monkeypatch, tmp_path
):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    headers = {"Authorization": auth}
    run_id = create_run("Quality tab automatic quality")
    ingest(
        client,
        auth,
        "quality-tab-flags.csv",
        "Time (h),DO (%),Temperature (C)\n0,250,20\n2,1100,20\n3,-5,-300\n",
        run_id,
    )

    def listing(**params):
        response = client.get(
            "/api/data/normalized", params={"run_id": run_id, **params}, headers=headers
        )
        assert response.status_code == 200, response.text
        return response.json()["measurements"]

    points = {(row["column_name"], row["row_index"]): row for row in listing()}
    at_250, upper, lower = (points[("DO (%)", index)] for index in range(3))
    assert (at_250["quality"], at_250["validation_flags"]) == ("good", None)
    for row, rule, message, params in (
        (
            upper,
            "above_threshold",
            "Above pure oxygen at the calibration pressure",
            {"value": 1100, "max": 477},
        ),
        (lower, "below_threshold", "Below the calibrated zero", {"value": -5, "min": 0}),
    ):
        assert row["quality"] == "good"
        assert row["validation_flags"] == [
            {"rule": rule, "severity": "warn", "message": message, "params": params}
        ]
    in_range, out_of_range = points[("Temperature (C)", 0)], points[("Temperature (C)", 2)]
    assert out_of_range["quality"] == "suspect"
    assert [flag["rule"] for flag in out_of_range["validation_flags"]] == [
        "below_range",
        "below_threshold",
    ]
    assert (out_of_range["unit_resolution"], out_of_range["measurement_type_version"]) == (
        in_range["unit_resolution"],
        in_range["measurement_type_version"],
    )
    assert out_of_range["measurement_type_version"] is not None

    restored = client.post(
        "/api/curation/measurements/restore-quality",
        json={
            "points": [_point(out_of_range)],
            "reason": "Probe recalibrated",
            "change_reason": "recalibration",
        },
        headers=keyed(headers),
    )
    assert restored.status_code == 200, restored.text

    marked = client.post(
        "/api/curation/measurements/mark-invalid",
        json={
            "points": [_point(in_range)],
            "reason": "Bubble on the probe",
            "change_reason": "data_curation",
        },
        headers=keyed(headers),
    )
    assert marked.status_code == 200, marked.text

    assert [
        (row["column_name"], row["row_index"], row["quality"], row["curated_quality"])
        for row in listing(quality="bad")
    ] == [("Temperature (C)", 0, "good", "bad")]
    assert {(row["column_name"], row["row_index"]) for row in listing(quality="good")} == {
        ("DO (%)", 0),
        ("DO (%)", 1),
        ("DO (%)", 2),
        ("Temperature (C)", 1),
        ("Temperature (C)", 2),
    }
    assert listing(quality="suspect") == []


@pytest.mark.integration
def test_flagged_points_list_automatic_rules_and_the_action_that_set_quality(
    requires_postgres, client, monkeypatch, tmp_path
):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    headers = {"Authorization": auth}
    run_id = create_run("Flagged points")
    ingest(
        client,
        auth,
        "flagged-points.csv",
        "Time (h),Temperature (C)\n0,20\n2,-300\n3,-310\n",
        run_id,
    )

    def listing(**params):
        response = client.get(f"/api/runs/{run_id}/flagged-points", params=params, headers=headers)
        assert response.status_code == 200, response.text
        return response.json()

    first = listing(limit=1)
    assert (first["total"], first["offset"], first["limit"]) == (2, 0, 1)
    (automatic,) = first["points"]
    assert (
        automatic["metric_code"],
        automatic["time_hours"],
        automatic["value"],
        automatic["quality"],
        [flag["rule"] for flag in automatic["validation_flags"]],
        automatic["curation"],
    ) == ("temperature", 2.0, -300.0, "suspect", ["below_range", "below_threshold"], None)
    assert [point["time_hours"] for point in listing(limit=1, offset=1)["points"]] == [3.0]
    selected = listing(**_point(automatic))
    assert selected["total"] == 1
    assert [point["time_hours"] for point in selected["points"]] == [2.0]

    response = client.post(
        "/api/curation/measurements/restore-quality",
        json={
            "points": [_point(automatic)],
            "reason": "Verified against a second probe",
            "change_reason": "data_curation",
        },
        headers=keyed(headers),
    )
    assert response.status_code == 200, response.text
    (remaining,) = listing()["points"]
    response = client.post(
        "/api/curation/measurements/mark-invalid",
        json={
            "points": [_point(remaining)],
            "reason": "Probe disconnected",
            "change_reason": "data_curation",
        },
        headers=keyed(headers),
    )
    assert response.status_code == 200, response.text

    (curated,) = listing()["points"]
    assert (curated["time_hours"], curated["quality"]) == (3.0, "bad")
    assert (curated["curation"]["action_type"], curated["curation"]["reason"]) == (
        "mark_invalid",
        "Probe disconnected",
    )


@pytest.mark.integration
def test_quality_tab_reads_one_metric_window_and_the_curatable_metrics(
    requires_postgres, client, monkeypatch, tmp_path
):
    """The Quality tab asks the server for one metric's rows in a window, not the whole run (#1287)."""
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    headers = {"Authorization": auth}
    run_id = create_run("Quality tab scoped reads")
    ingest(
        client,
        auth,
        "quality-tab-scoped.csv",
        "Time (h),Glucose (g/L),OD 600,pH (furlongs)\n"
        "0.5,11.0,0.1,1\n1.0,12.0,0.2,2\n2.0,13.0,0.3,3\n",
        run_id,
    )

    metrics = client.get(f"/api/runs/{run_id}/curation-metrics", headers=headers)
    assert metrics.status_code == 200, metrics.text
    listed = metrics.json()["metrics"]
    assert [(metric["label"], metric["count"]) for metric in listed] == [
        ("Glucose concentration", 3),
        ("Optical density (600nm)", 3),
    ]
    glucose_id = listed[0]["id"]

    window = client.get(
        "/api/data/normalized",
        params={
            "run_id": run_id,
            "measurement_type_id": glucose_id,
            "start_hours": 1.0,
            "end_hours": 2.0,
        },
        headers=headers,
    )
    assert window.status_code == 200, window.text
    rows = window.json()["measurements"]
    assert [(row["time_hours"], row["value_numeric"]) for row in rows] == [
        (1.0, 12.0),
        (2.0, 13.0),
    ]
    assert window.json()["total"] == 2

    with SessionLocal() as db:
        db.execute(
            text(
                "UPDATE measurement_channels SET time_hours[2] = 'NaN' "
                "WHERE run_id = :run_id AND column_name = 'Glucose (g/L)'"
            ),
            {"run_id": run_id},
        )
        db.commit()

    metrics = client.get(f"/api/runs/{run_id}/curation-metrics", headers=headers)
    assert [(metric["label"], metric["count"]) for metric in metrics.json()["metrics"]] == [
        ("Glucose concentration", 2),
        ("Optical density (600nm)", 3),
    ]
    opened = client.get(
        "/api/data/normalized",
        params={"run_id": run_id, "measurement_type_id": glucose_id, "start_hours": 0.0},
        headers=headers,
    )
    assert [row["time_hours"] for row in opened.json()["measurements"]] == [0.5, 2.0]


@pytest.mark.integration
def test_curation_history_pages_by_offset(requires_postgres, client, monkeypatch, tmp_path):
    """History past one page continues on the next instead of stopping at 50 (#1287)."""
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    headers = {"Authorization": auth}
    run_id = create_run("Quality tab history paging")
    started = datetime(2026, 10, 1, tzinfo=timezone.utc)
    with SessionLocal() as db:
        for minute in range(51):
            db.add(
                CurationAction(
                    workspace_id=INGEST_WORKSPACE_ID,
                    action_type="mark_suspect",
                    status="applied",
                    actor="curator",
                    reason=f"action {minute}",
                    audit_target_metadata={"run_ids": [run_id]},
                    created_at=started + timedelta(minutes=minute),
                )
            )
        db.commit()

    first = client.get(
        f"/api/runs/{run_id}/curation-actions", params={"limit": 50}, headers=headers
    )
    assert first.status_code == 200, first.text
    page = first.json()
    assert (page["total"], page["limit"], page["offset"], len(page["actions"])) == (51, 50, 0, 50)
    assert page["actions"][0]["reason"] == "action 50"

    second = client.get(
        f"/api/runs/{run_id}/curation-actions",
        params={"limit": 50, "offset": 50},
        headers=headers,
    )
    assert second.status_code == 200, second.text
    page = second.json()
    assert (page["total"], page["limit"], page["offset"]) == (51, 50, 50)
    assert [action["reason"] for action in page["actions"]] == ["action 0"]
