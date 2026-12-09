"""Unavailable source observations break plot continuity (#1288).

`docs/contracts/run-data.md`, "Unavailable observations". The CSV
producer refuses non-finite tokens, so a stand-in producer turns the CSV value -1 into
the record a source with NaN tokens emits.
"""

from __future__ import annotations

import io
import json
from uuid import UUID

import pytest
from sqlalchemy import select

from app.core.csv_processor import CSVProcessor
from app.db.database import SessionLocal
from app.models.domain import MeasurementChannel, MeasurementNormalized, MeasurementRaw, Run
from app.workers.ingestion import IngestionWorker
from tests.layout_profile_fixtures import HOURS, document, value
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    keyed,
    prepare_catalog,
    seen_channel,
)
from tests.unit_resolution_support import ingest_auth as ingest_auth

pytestmark = pytest.mark.integration

UNAVAILABLE_SENTINEL = -1.0


@pytest.fixture
def nan_producer(monkeypatch):
    """Emit the CSV value -1 as a retained NaN observation."""
    parse_to_raw = CSVProcessor.parse_to_raw

    def parse_with_nan(self, file_path, **reading):
        result = parse_to_raw(self, file_path, **reading)
        for record in result["raw_records"]:
            if record["value_numeric"] == UNAVAILABLE_SENTINEL:
                record.update(value_numeric=None, value_raw="NaN", value_condition="nan")
        return result

    monkeypatch.setattr(CSVProcessor, "parse_to_raw", parse_with_nan)


def _csv(values: list[tuple[float, float]]) -> str:
    return "Time (h),Glucose (g/L)\n" + "".join(f"{time},{value}\n" for time, value in values)


def _ingest(client, ingest_auth, content: str, **form: str) -> dict:
    prepare_catalog()
    with SessionLocal() as db:
        run = Run(
            workspace_id=INGEST_WORKSPACE_ID,
            name="unavailable observations",
            status="completed",
            timezone="UTC",
        )
        db.add(run)
        db.commit()
        run_id = str(run.id)
    response = client.post(
        "/api/upload",
        data={"timezone": "UTC", "run_id": run_id, **form},
        files={"file": ("unavailable.csv", io.BytesIO(content.encode("utf-8")), "text/csv")},
        headers=keyed({"Authorization": ingest_auth}),
    )
    assert response.status_code == 202, response.text
    with SessionLocal() as db:
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None
    return {**response.json(), "run_id": run_id}


def _variable(client, ingest_auth, run_id: str, **params) -> dict:
    response = client.get(
        f"/api/runs/{run_id}/data",
        params={"series_representation": "acquisition-v1", "max_points": 10_000, **params},
        headers={"Authorization": ingest_auth},
    )
    assert response.status_code == 200, response.text
    (variable,) = response.json()["variables"]
    return variable


def test_layout_missing_markers_break_the_plot_line_and_blank_cells_do_not(
    client, monkeypatch, ingest_auth
):
    layout = document(["Time (h)", "Glucose (g/L)"], [HOURS, value()], missing=("BAD",))
    accepted = _ingest(
        client,
        ingest_auth,
        "Time (h),Glucose (g/L)\n0,0.50\n1,\n2,0.48\n3,BAD\n4,BAD\n5,0.45\n6,NaN\n7,0.43\n8,0.42\n",
        layout_profile=json.dumps(layout),
    )

    with SessionLocal() as db:
        rows = db.scalars(
            select(MeasurementRaw)
            .where(MeasurementRaw.data_source_id == UUID(accepted["data_source_id"]))
            .order_by(MeasurementRaw.row_index)
        )
        assert [(r.row_index, r.value_numeric, r.value_raw, r.value_condition) for r in rows] == [
            (1, 0.50, "0.50", "finite"),
            (3, 0.48, "0.48", "finite"),
            (4, None, "BAD", "invalid_lexical"),
            (5, None, "BAD", "invalid_lexical"),
            (6, 0.45, "0.45", "finite"),
            (7, None, "NaN", "nan"),
            (8, 0.43, "0.43", "finite"),
            (9, 0.42, "0.42", "finite"),
        ]

    variable = _variable(client, ingest_auth, accepted["run_id"])
    assert variable["times"] == [0.0, 2.0, 5.0, 7.0, 8.0]
    assert variable["gap_after"] == [False, True, True, False, False]
    assert variable["gap_reasons"] == [None, "source_unavailable", "source_unavailable", None, None]


def test_nan_between_finite_observations_breaks_the_line(
    client, monkeypatch, nan_producer, ingest_auth
):
    accepted = _ingest(
        client,
        ingest_auth,
        _csv([(0, 0.1), (1, 0.2), (2, 0.3), (3, UNAVAILABLE_SENTINEL), (4, 0.5), (5, 0.6)]),
    )

    variable = _variable(client, ingest_auth, accepted["run_id"])

    assert variable["times"] == [0.0, 1.0, 2.0, 4.0, 5.0]
    assert variable["gap_after"] == [False, False, True, False, False]
    assert variable["gap_reasons"] == [None, None, "source_unavailable", None, None]
    assert variable["terminal_gap_reason"] is None
    assert variable["original_point_count"] == 5
    with SessionLocal() as db:
        raw, normalized = (
            db.query(MeasurementRaw, MeasurementNormalized)
            .join(
                MeasurementNormalized, MeasurementNormalized.raw_measurement_id == MeasurementRaw.id
            )
            .filter(
                MeasurementRaw.data_source_id == UUID(accepted["data_source_id"]),
                MeasurementRaw.row_index == 3,
            )
            .one()
        )
        assert (raw.value_raw, raw.value_numeric, raw.value_condition) == ("NaN", None, "nan")
        assert (normalized.value_numeric, normalized.value_condition) == (None, "nan")


def test_trailing_nan_marks_the_series_end(client, monkeypatch, nan_producer, ingest_auth):
    accepted = _ingest(
        client,
        ingest_auth,
        _csv([(0, 0.1), (1, 0.2), (2, 0.3), (3, 0.4), (4, 0.5), (5, UNAVAILABLE_SENTINEL)]),
    )

    variable = _variable(client, ingest_auth, accepted["run_id"])

    assert variable["gap_after"] == [False] * 5
    assert variable["gap_reasons"] == [None] * 5
    assert variable["terminal_gap_reason"] == "source_unavailable"


def test_nan_just_outside_a_window_changes_nothing_inside_it(
    client, monkeypatch, nan_producer, ingest_auth
):
    accepted = _ingest(
        client,
        ingest_auth,
        _csv([(0, 0.1), (1, 0.2), (2, 0.3), (3, 0.4), (4, 0.5), (5, UNAVAILABLE_SENTINEL)]),
    )

    before = _variable(client, ingest_auth, accepted["run_id"], start_hours=0, end_hours=4.5)
    including = _variable(client, ingest_auth, accepted["run_id"], start_hours=0, end_hours=5)

    assert before["times"] == [0.0, 1.0, 2.0, 3.0, 4.0]
    assert before["original_point_count"] == 5
    assert before["gap_after"] == [False] * 5
    assert before["terminal_gap_reason"] is None
    assert including["original_point_count"] == 5
    assert including["terminal_gap_reason"] == "source_unavailable"


def test_decimation_keeps_the_unavailable_break_apart_from_a_cadence_gap(
    client, monkeypatch, nan_producer, ingest_auth
):
    rows = [(hour, 1.0 + hour / 1000) for hour in range(200)]
    rows[100] = (100, UNAVAILABLE_SENTINEL)
    rows += [(hour, 2.0 + hour / 1000) for hour in range(300, 310)]
    accepted = _ingest(client, ingest_auth, _csv(rows))

    variable = _variable(client, ingest_auth, accepted["run_id"], max_points=10)

    breaks = [
        (variable["times"][index], variable["times"][index + 1], reason)
        for index, reason in enumerate(variable["gap_reasons"])
        if reason is not None
    ]
    assert len(variable["times"]) <= 10
    assert variable["original_point_count"] == 209
    assert sum(variable["gap_after"]) == 2
    (before_nan, after_nan, nan_reason), (before_gap, after_gap, gap_reason) = breaks
    assert nan_reason == "source_unavailable"
    assert before_nan < 100 < after_nan
    assert gap_reason == "cadence"
    assert before_gap <= 199 and after_gap >= 300


def test_unavailable_value_breaks_the_line_whatever_its_quality(
    client, monkeypatch, nan_producer, ingest_auth
):
    accepted = _ingest(client, ingest_auth, _csv([(0, 0.1), (1, UNAVAILABLE_SENTINEL), (2, 0.3)]))
    finite = [
        {
            "data_source_id": accepted["data_source_id"],
            "column_name": "Glucose (g/L)",
            "row_index": row,
        }
        for row in (0, 2)
    ]
    marked = client.post(
        "/api/curation/measurements/mark-suspect",
        json={"points": finite, "reason": "Probe review"},
        headers=keyed({"Authorization": ingest_auth}),
    )
    assert marked.status_code == 200, marked.text
    edited = client.post(
        "/api/curation/measurements/edit-value",
        json={
            "point": {**finite[0], "row_index": 1},
            **seen_channel(accepted["data_source_id"], "Glucose (g/L)"),
            "reason": "Fill the missing reading",
            "value_numeric": 0.2,
        },
        headers=keyed({"Authorization": ingest_auth}),
    )
    assert (edited.status_code, edited.json()) == (422, {"detail": {"code": "value_kind_change"}})
    listing = client.get(
        "/api/data/normalized",
        params={"run_id": accepted["run_id"]},
        headers={"Authorization": ingest_auth},
    )
    assert [
        (row["row_index"], row["value_numeric"], row["curated_value_numeric"])
        for row in listing.json()["measurements"]
    ] == [(0, 0.1, 0.1), (1, None, None), (2, 0.3, 0.3)]

    variable = _variable(client, ingest_auth, accepted["run_id"], quality="suspect")

    assert variable["times"] == [0.0, 2.0]
    assert variable["qualities"] == ["suspect", "suspect"]
    assert variable["gap_after"] == [True, False]
    assert variable["gap_reasons"] == ["source_unavailable", None]
    assert variable["original_point_count"] == 2


def test_withheld_unavailable_value_does_not_break_the_line(
    client, monkeypatch, nan_producer, ingest_auth
):
    accepted = _ingest(client, ingest_auth, _csv([(0, 0.1), (1, UNAVAILABLE_SENTINEL), (2, 0.3)]))
    run_id = accepted["run_id"]
    assert _variable(client, ingest_auth, run_id)["gap_reasons"] == ["source_unavailable", None]

    with SessionLocal() as db:
        channel = db.scalars(
            select(MeasurementChannel).where(MeasurementChannel.run_id == UUID(run_id))
        ).one()
        channel.unit_review = {
            "schema_version": 2,
            "groups": [
                {
                    "decision": "withheld",
                    "metric_id": str(channel.measurement_type_id),
                    "metric_version": channel.measurement_type_version,
                    "unit_id": str(channel.unit_id),
                    "rows": [[1, 1]],
                }
            ],
        }
        db.commit()

    variable = _variable(client, ingest_auth, run_id)

    assert variable["times"] == [0.0, 2.0]
    assert variable["gap_after"] == [False, False]
    assert variable["gap_reasons"] == [None, None]


PLOTTED_FIELDS = (
    "times",
    "values",
    "qualities",
    "median_interval_hours",
    "gap_after",
    "gap_reasons",
    "terminal_gap_reason",
    "original_point_count",
    "downsampled",
)


def test_a_run_of_unavailable_values_is_one_break(client, monkeypatch, nan_producer, ingest_auth):
    single = _ingest(client, ingest_auth, _csv([(0, 0.1), (1, UNAVAILABLE_SENTINEL), (501, 0.2)]))
    run = _ingest(
        client,
        ingest_auth,
        _csv([(0, 0.1)] + [(hour, UNAVAILABLE_SENTINEL) for hour in range(1, 501)] + [(501, 0.2)]),
    )

    single_variable = _variable(client, ingest_auth, single["run_id"])
    run_variable = _variable(client, ingest_auth, run["run_id"])

    assert run_variable["times"] == [0.0, 501.0]
    assert run_variable["values"] == [0.1, 0.2]
    assert run_variable["gap_after"] == [True, False]
    assert run_variable["gap_reasons"] == ["source_unavailable", None]
    assert run_variable["terminal_gap_reason"] is None
    assert run_variable["original_point_count"] == 2
    assert {field: run_variable[field] for field in PLOTTED_FIELDS} == {
        field: single_variable[field] for field in PLOTTED_FIELDS
    }
