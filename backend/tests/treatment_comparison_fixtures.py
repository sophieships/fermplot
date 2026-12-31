"""Treatment comparisons reviewed in Compare and the definitions that save them."""

from copy import deepcopy
from uuid import uuid4

import pytest

from tests.assay_upload_fixtures import _upload_assays
from tests.condition_fixtures import _assign, _condition_cells
from tests.scientific_query_fixtures import comparison_body
from tests.unit_resolution_support import manual_result, manual_sample, prepare_catalog

TITER = "synthetic_artifact_titer"
TITER_VALUES = ((1.0, 3.0, 5.0), (2.0, 6.0, 10.0), (4.0, 10.0, 12.0), (7.0, 8.0))
AT_TIMES = [
    {"metric_code": TITER, "requested_hours": 1},
    {"metric_code": "glucose", "requested_hours": 1},
]


def review_treatments(study, **options):
    """Return the grouped comparison Compare would show for the study's runs."""
    return comparison_body(
        study.client.post(
            "/api/runs/compare",
            json={
                "series_representation": "acquisition-v2",
                "group_by": "treatment",
                "run_ids": list(map(str, study.run_ids)),
                "event_anchor_kind": None,
                **options,
            },
        )
    )


def reviewed_spec(compared, **display):
    """Save a reviewed comparison as drawn, with every computed panel by default."""
    transport = {
        "series_representation",
        "group_by",
        "include_members",
        "expected_revisions",
        "expected_catalog_fingerprint",
    }
    return {
        "kind": "treatment_comparison:v1",
        "schema_version": 1,
        "title": "Titer and glucose by setpoint",
        "request": {
            key: value for key, value in compared["request"].items() if key not in transport
        },
        "display": {
            "spread": "sd",
            "units": "warn",
            "view": "grid",
            "panel_ids": [grid["panel_id"] for grid in compared["treatment_grids"]],
            "summary_columns": [],
            **display,
        },
        "capture": {
            **{
                key: compared[key]
                for key in ("fingerprint", "catalog_fingerprint", "input_revisions")
            },
            **deepcopy(
                {key: value for key, value in compared["request"].items() if key == "at_times"}
            ),
        },
    }


def panel_of(compared, metric_code):
    """Return the one computed panel of a metric."""
    [panel] = [
        grid["panel_id"]
        for grid in compared["treatment_grids"]
        if grid["panel"]["metric_code"] == metric_code
    ]
    return panel


def mark_reading_invalid(study, run_id, value):
    """Exclude a run's one titer reading with this value, as a curator would."""
    listing = study.client.get("/api/data/normalized", params={"run_id": str(run_id)})
    assert listing.status_code == 200, listing.text
    [reading] = [row for row in listing.json()["measurements"] if row["value_numeric"] == value]
    point = {key: reading[key] for key in ("data_source_id", "column_name", "row_index")}
    marked = study.client.post(
        "/api/curation/measurements/mark-invalid",
        headers={"Idempotency-Key": str(uuid4())},
        json={"change_reason": "data_curation", "points": [point], "reason": "Probe drift"},
    )
    assert marked.status_code == 200, marked.text


@pytest.fixture
def grouped_study(series_study, monkeypatch, tmp_path):
    """Two setpoints with a titer sensor in each run and glucose from imported and typed assays.

    The last run has no glucose, and the second run's 1 h glucose is recorded as bad.
    """
    monkeypatch.setenv("FEATURE_REPORTS_ENABLED", "true")
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    study = series_study
    prepare_catalog()
    study.setpoints = _condition_cells(study, "Setpoint", ["1", "1", "2", "2"])
    _assign(study, study.setpoints)
    first, second, third, _ = map(str, study.run_ids)
    for run_id, rows in (
        (first, "A-0,,0,glucose,10,g/L,good\nA-1,,1,glucose,6,g/L,good\n"),
        (second, "B-0,,0,glucose,12,g/L,good\nB-1,,1,glucose,99,g/L,bad\n"),
    ):
        _upload_assays(study.client, "Bearer unused", run_id, rows)
    sample = manual_sample(study.client, {}, third, sample_code="C-1", sample_time_hours=1)
    study.manual_result_id = manual_result(
        study.client,
        {},
        sample,
        measurement_type_code="glucose",
        unit_symbol="g/L",
        value_numeric=3,
    )
    return study
