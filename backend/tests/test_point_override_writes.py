"""Point overrides written by curation and kept true across reprocesses."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import CurationAction, MeasurementPointOverride, MeasurementType
from tests.test_curation_orphan_replay import (
    FIRST_ROW_ONLY_CSV,
    WITHOUT_GLUCOSE_CSV,
    _reprocess_with,
)
from tests.test_curation_reprocess import (
    SOURCE_CSV,
    _enqueue_reprocess,
    _measurement_for_source_cell,
    _point,
    _remap_column,
    _run_reprocess,
    _upload_and_ingest,
)
from tests.unit_resolution_support import ingest_session, keyed, seen_channel

GLUCOSE = "Glucose (g/L)"
OD = "OD 600"
PH = "pH"
SHIFTED_VALUES_CSV = "Time (h),Glucose (g/L),OD 600,pH\n0,20.0,0.30,7.1\n2,21.0,0.40,6.9\n"


class Curation:
    """The curation API as one scientist drives it."""

    def __init__(self, client, monkeypatch):
        auth = ingest_session()
        self._client = client
        self._headers = {"Authorization": auth}

    def post(self, path: str, **body) -> str:
        response = self._client.post(
            f"/api/curation/{path}",
            json={"change_reason": "data_curation", **body},
            headers=keyed(self._headers),
        )
        assert response.status_code == 200, response.text
        return response.json()["id"]

    def mark(self, kind: str, *points: dict) -> str:
        return self.post(f"measurements/{kind}", points=list(points), reason="Probe review")

    def edit(self, point: dict, value: float) -> str:
        return self.post(
            "measurements/edit-value",
            point=point,
            **seen_channel(point["data_source_id"], point["column_name"]),
            reason="Transcription fix",
            value_numeric=value,
        )

    def edit_as_read(self, point: dict, value: float, seen: dict):
        """Send a value edit that names the metric and unit the caller read earlier."""
        return self._client.post(
            "/api/curation/measurements/edit-value",
            json={
                "point": point,
                **seen,
                "reason": "Transcription fix",
                "value_numeric": value,
                "change_reason": "correction",
            },
            headers=keyed(self._headers),
        )

    def reverse(self, action_id: str) -> str:
        return self.post(f"actions/{action_id}/reverse", reason="Review revised")

    def read_point(self, run_id: str, point: dict) -> dict:
        response = self._client.get(
            "/api/data/normalized", params={"run_id": run_id}, headers=self._headers
        )
        assert response.status_code == 200, response.text
        (row,) = [
            row
            for row in response.json()["measurements"]
            if all(row[key] == value for key, value in point.items())
        ]
        return row


def _overrides(action_id: str) -> list[tuple[str, str, int, str | None, float | None]]:
    with SessionLocal() as db:
        rows = db.scalars(
            select(MeasurementPointOverride).where(
                MeasurementPointOverride.curation_action_id == UUID(action_id)
            )
        ).all()
        return sorted(
            (str(row.data_source_id), row.column_name, row.row_index, row.quality, row.value)
            for row in rows
        )


def _curated(source_id: str, column_name: str, row_index: int) -> tuple[str, float | None]:
    with SessionLocal() as db:
        point = _measurement_for_source_cell(
            db, source_id=source_id, column_name=column_name, row_index=row_index
        )
        return point.quality, point.value


@pytest.fixture
def ingested(requires_postgres, client, monkeypatch, tmp_path: Path):
    payload = _upload_and_ingest(client, monkeypatch, tmp_path)
    return payload, Curation(client, monkeypatch)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("kind", "quality"),
    [("mark-invalid", "bad"), ("mark-suspect", "suspect"), ("restore-quality", "good")],
)
def test_quality_action_overrides_the_quality_of_each_target(ingested, kind, quality):
    payload, curation = ingested
    source_id = payload["data_source_id"]

    action_id = curation.mark(kind, _point(source_id, GLUCOSE, 0), _point(source_id, OD, 1))

    assert _overrides(action_id) == [
        (source_id, GLUCOSE, 0, quality, None),
        (source_id, OD, 1, quality, None),
    ]


@pytest.mark.integration
def test_edit_overrides_the_value_and_leaves_the_quality_alone(ingested):
    payload, curation = ingested
    source_id = payload["data_source_id"]
    curation.mark("mark-suspect", _point(source_id, OD, 1))

    action_id = curation.edit(_point(source_id, OD, 1), 0.5)

    assert _overrides(action_id) == [(source_id, OD, 1, None, 0.5)]
    assert _curated(source_id, OD, 1) == ("suspect", 0.5)


def _written() -> tuple[int, int]:
    """Count the value edits recorded and the overrides held."""
    with SessionLocal() as db:
        return (
            db.query(CurationAction).filter(CurationAction.action_type == "edit_value").count(),
            db.query(MeasurementPointOverride).count(),
        )


@pytest.mark.integration
def test_edit_of_a_column_remapped_after_it_was_read_is_refused_and_writes_nothing(ingested):
    payload, curation = ingested
    source_id = payload["data_source_id"]
    read_before_remap = seen_channel(source_id, PH)
    _remap_column(source_id, "The third column is a temperature probe")
    current = seen_channel(source_id, PH)
    before = _curated(source_id, PH, 0)

    refused = curation.edit_as_read(_point(source_id, PH, 0), 7.4, read_before_remap)

    assert refused.status_code == 409, refused.text
    detail = refused.json()["detail"]
    assert current["measurement_type_id"] != read_before_remap["measurement_type_id"]
    assert (detail["code"], detail["measurement_type_id"], detail["unit"]) == (
        "point_channel_changed",
        current["measurement_type_id"],
        current["unit"],
    )
    assert _written() == (0, 0)
    assert _curated(source_id, PH, 0) == before


@pytest.mark.integration
def test_edit_that_names_another_unit_than_the_point_has_is_refused(ingested):
    payload, curation = ingested
    source_id = payload["data_source_id"]
    seen = seen_channel(source_id, GLUCOSE)

    refused = curation.edit_as_read(_point(source_id, GLUCOSE, 0), 14.0, {**seen, "unit": "mg/L"})

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "point_channel_changed"
    assert refused.json()["detail"]["unit"] == seen["unit"]
    assert _written() == (0, 0)
    assert _curated(source_id, GLUCOSE, 0) == ("good", 13.0)


@pytest.mark.integration
def test_note_and_remap_hold_no_override(ingested):
    payload, curation = ingested
    source_id = payload["data_source_id"]

    note_id = curation.post(
        "measurements/deviation-note",
        points=[_point(source_id, GLUCOSE, 0)],
        note="Foam at the probe",
    )
    remap = _remap_column(source_id, "The third column is a temperature probe")

    assert _overrides(note_id) == []
    assert _overrides(str(remap.id)) == []


@pytest.mark.integration
def test_latest_applied_action_wins_each_field(ingested):
    payload, curation = ingested
    source_id = payload["data_source_id"]
    target = _point(source_id, GLUCOSE, 0)

    curation.mark("mark-invalid", target)
    curation.edit(target, 14.0)
    curation.mark("mark-suspect", target)
    curation.edit(target, 14.5)

    assert _curated(source_id, GLUCOSE, 0) == ("suspect", 14.5)


@pytest.mark.integration
def test_reversing_a_quality_mark_leaves_a_later_value_edit(ingested):
    payload, curation = ingested
    source_id = payload["data_source_id"]
    target = _point(source_id, GLUCOSE, 0)
    mark_id = curation.mark("mark-invalid", target)
    curation.edit(target, 14.0)

    reversal_id = curation.reverse(mark_id)

    assert _overrides(reversal_id) == []
    assert _curated(source_id, GLUCOSE, 0) == ("good", 14.0)


@pytest.mark.integration
def test_reversed_quality_mark_follows_automatic_quality_through_reprocess(ingested):
    payload, curation = ingested
    source_id, run_id = payload["data_source_id"], payload["run_id"]
    target = _point(source_id, GLUCOSE, 0)
    mark_id = curation.mark("mark-invalid", target)
    reversal_id = curation.reverse(mark_id)
    live_point = curation.read_point(run_id, target)

    with SessionLocal() as db:
        metric = db.scalars(select(MeasurementType).where(MeasurementType.code == "glucose")).one()
        metric.valid_range_min = Decimal("14")
        metric.quality_rules = [{"rule": "range", "severity": "warn"}]
        db.commit()
    job_id = _enqueue_reprocess(source_id)
    job = _run_reprocess()

    assert (job.id, job.status) == (job_id, "completed")
    replayed = curation.read_point(run_id, target)
    assert (replayed["quality"], replayed["curated_quality"]) == ("suspect", "suspect")
    assert (live_point["quality"], live_point["curated_quality"]) == ("good", "good")
    assert _overrides(mark_id) == [(source_id, GLUCOSE, 0, "bad", None)]
    assert _overrides(reversal_id) == []


@pytest.mark.integration
@pytest.mark.parametrize(
    ("order", "first_quality"), [((0, 1), "suspect"), ((1, 0), "bad")], ids=["older", "newer"]
)
def test_quality_reversals_keep_the_remaining_mark(ingested, order, first_quality):
    payload, curation = ingested
    source_id, run_id = payload["data_source_id"], payload["run_id"]
    target = _point(source_id, GLUCOSE, 0)
    marks = [curation.mark(kind, target) for kind in ("mark-invalid", "mark-suspect")]

    first = curation.reverse(marks[order[0]])
    assert curation.read_point(run_id, target)["curated_quality"] == first_quality
    with SessionLocal() as db:
        reversal = db.get_one(CurationAction, UUID(first))
        assert reversal.after_state is not None
        assert reversal.after_state["measurements"][0]["quality"] == first_quality

    second = curation.reverse(marks[order[1]])
    assert curation.read_point(run_id, target)["curated_quality"] == "good"
    assert _overrides(marks[0]) == [(source_id, GLUCOSE, 0, "bad", None)]
    assert _overrides(marks[1]) == [(source_id, GLUCOSE, 0, "suspect", None)]
    assert _overrides(first) + _overrides(second) == []


@pytest.mark.integration
@pytest.mark.parametrize(
    ("order", "first_value"), [((0, 1), 14.5), ((1, 0), 14.0)], ids=["older", "newer"]
)
def test_value_reversals_keep_the_remaining_edit(ingested, order, first_value):
    payload, curation = ingested
    source_id, run_id = payload["data_source_id"], payload["run_id"]
    target = _point(source_id, GLUCOSE, 0)
    edits = [curation.edit(target, value) for value in (14.0, 14.5)]

    first = curation.reverse(edits[order[0]])
    assert curation.read_point(run_id, target)["curated_value_numeric"] == first_value
    with SessionLocal() as db:
        reversal = db.get_one(CurationAction, UUID(first))
        assert reversal.after_state is not None
        assert reversal.after_state["measurements"][0]["value_numeric"] == first_value

    second = curation.reverse(edits[order[1]])
    assert curation.read_point(run_id, target)["curated_value_numeric"] == 13.0
    assert _overrides(edits[0]) == [(source_id, GLUCOSE, 0, None, 14.0)]
    assert _overrides(edits[1]) == [(source_id, GLUCOSE, 0, None, 14.5)]
    assert _overrides(first) + _overrides(second) == []


@pytest.mark.integration
def test_replay_removes_a_historical_reversal_override(ingested):
    payload, curation = ingested
    source_id = payload["data_source_id"]
    mark_id = curation.mark("mark-invalid", _point(source_id, GLUCOSE, 0))
    reversal_id = curation.reverse(mark_id)
    with SessionLocal() as db:
        reversal = db.get_one(CurationAction, UUID(reversal_id))
        db.merge(
            MeasurementPointOverride(
                curation_action_id=reversal.id,
                workspace_id=reversal.workspace_id,
                data_source_id=UUID(source_id),
                column_name=GLUCOSE,
                row_index=0,
                quality="good",
            )
        )
        db.commit()

    assert _overrides(reversal_id) == [(source_id, GLUCOSE, 0, "good", None)]

    _reprocess_with(source_id, SOURCE_CSV)

    assert _overrides(reversal_id) == []


@pytest.mark.integration
def test_reversing_a_value_edit_leaves_a_later_quality_mark(ingested):
    payload, curation = ingested
    source_id = payload["data_source_id"]
    target = _point(source_id, GLUCOSE, 0)
    curation.mark("mark-invalid", target)
    edit_id = curation.edit(target, 14.0)
    curation.mark("mark-suspect", target)

    reversal_id = curation.reverse(edit_id)

    assert _overrides(reversal_id) == []
    assert _curated(source_id, GLUCOSE, 0) == ("suspect", 13.0)


@pytest.mark.integration
def test_reprocess_keeps_the_rows_of_a_replayed_action(ingested):
    payload, curation = ingested
    source_id, run_id = payload["data_source_id"], payload["run_id"]
    mark_id = curation.mark("mark-invalid", _point(source_id, GLUCOSE, 0))
    edit_id = curation.edit(_point(source_id, OD, 1), 0.5)
    target = _point(source_id, GLUCOSE, 1)
    reversed_edit_id = curation.edit(target, 16.0)
    reversal_id = curation.reverse(reversed_edit_id)
    live_value = curation.read_point(run_id, target)["curated_value_numeric"]
    action_ids = [mark_id, edit_id, reversed_edit_id, reversal_id]
    live_overrides = [_overrides(action_id) for action_id in action_ids]

    _reprocess_with(source_id, SHIFTED_VALUES_CSV)

    assert curation.read_point(run_id, target)["curated_value_numeric"] == 21.0
    assert _curated(source_id, GLUCOSE, 0) == ("bad", 20.0)
    assert live_value == 15.0
    assert live_overrides == [
        [(source_id, GLUCOSE, 0, "bad", None)],
        [(source_id, OD, 1, None, 0.5)],
        [(source_id, GLUCOSE, 1, None, 16.0)],
        [],
    ]
    assert [_overrides(action_id) for action_id in action_ids] == live_overrides


@pytest.mark.integration
@pytest.mark.parametrize(
    "without_a_target",
    [WITHOUT_GLUCOSE_CSV, FIRST_ROW_ONLY_CSV],
    ids=["column gone", "row gone"],
)
def test_orphan_holds_no_rows_until_a_reprocess_replays_it_again(ingested, without_a_target):
    payload, curation = ingested
    source_id = payload["data_source_id"]
    action_id = curation.mark(
        "mark-invalid", _point(source_id, GLUCOSE, 0), _point(source_id, GLUCOSE, 1)
    )
    kept_id = curation.edit(_point(source_id, OD, 0), 0.2)
    rows = _overrides(action_id)
    assert len(rows) == 2

    _reprocess_with(source_id, without_a_target)

    assert _overrides(action_id) == []
    assert _overrides(kept_id) == [(source_id, OD, 0, None, 0.2)]

    _reprocess_with(source_id, SOURCE_CSV)

    assert _overrides(action_id) == rows


@pytest.mark.integration
def test_orphan_in_one_source_keeps_its_rows_in_another(
    requires_postgres, client, monkeypatch, tmp_path: Path
):
    source_a = _upload_and_ingest(client, monkeypatch, tmp_path, filename="source-a.csv")[
        "data_source_id"
    ]
    source_b = _upload_and_ingest(client, monkeypatch, tmp_path, filename="source-b.csv")[
        "data_source_id"
    ]
    curation = Curation(client, monkeypatch)
    action_id = curation.mark(
        "mark-invalid", _point(source_a, GLUCOSE, 0), _point(source_b, GLUCOSE, 1)
    )

    _reprocess_with(source_a, WITHOUT_GLUCOSE_CSV, filename="source-a.csv")

    assert _overrides(action_id) == [(source_b, GLUCOSE, 1, "bad", None)]
