"""Point overrides written by curation and kept true across reprocesses."""

from __future__ import annotations

from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import (
    CHANNEL_QUALITY_CODES,
    CurationAction,
    Measurement,
    MeasurementChannel,
    MeasurementNormalized,
    MeasurementPointOverride,
    MeasurementRaw,
)
from tests.test_curation_orphan_replay import WITHOUT_GLUCOSE_CSV, _reprocess_with
from tests.test_curation_reprocess import (
    SOURCE_CSV,
    _measurement_for_source_cell,
    _remap_column,
    _upload_and_ingest,
)
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    authorize_ingest_api_key,
    keyed,
)

GLUCOSE = "Glucose (g/L)"
OD = "OD 600"
FIRST_ROW_ONLY_CSV = "Time (h),Glucose (g/L),OD 600,pH\n0,13.0,0.10,7.0\n"
SHIFTED_VALUES_CSV = "Time (h),Glucose (g/L),OD 600,pH\n0,20.0,0.30,7.1\n2,21.0,0.40,6.9\n"


class Curation:
    """The curation API as one scientist drives it."""

    def __init__(self, client, monkeypatch):
        api_key = f"point-overrides-{uuid4()}"
        authorize_ingest_api_key(monkeypatch, api_key)
        self._client = client
        self._headers = {"X-Api-Key": api_key}

    def post(self, path: str, **body) -> str:
        response = self._client.post(
            f"/api/curation/{path}", json=body, headers=keyed(self._headers)
        )
        assert response.status_code == 200, response.text
        return response.json()["id"]

    def mark(self, kind: str, *measurement_ids: str) -> str:
        return self.post(
            f"measurements/{kind}", measurement_ids=list(measurement_ids), reason="Probe review"
        )

    def edit(self, measurement_id: str, value: float) -> str:
        return self.post(
            f"measurements/{measurement_id}/edit-value",
            reason="Transcription fix",
            value_numeric=value,
        )

    def reverse(self, action_id: str) -> str:
        return self.post(f"actions/{action_id}/reverse", reason="Review revised")


def _cell(source_id: str, column_name: str, row_index: int) -> str:
    with SessionLocal() as db:
        return str(
            _measurement_for_source_cell(
                db, source_id=source_id, column_name=column_name, row_index=row_index
            ).id
        )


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
        return point.quality, point.value_numeric


def _assert_overrides_give_curated_rows(source_id: str) -> None:
    """Channel points with the applied overrides laid over them are the curated rows."""
    source = UUID(source_id)
    with SessionLocal() as db:
        curated = {
            (column_name, row_index): (point.value_numeric, point.quality)
            for point, column_name, row_index in db.execute(
                select(Measurement, MeasurementRaw.column_name, MeasurementRaw.row_index)
                .join(
                    MeasurementNormalized,
                    Measurement.normalized_measurement_id == MeasurementNormalized.id,
                )
                .join(MeasurementRaw, MeasurementNormalized.raw_measurement_id == MeasurementRaw.id)
                .where(MeasurementRaw.data_source_id == source)
            )
        }
        read = {}
        for channel in db.scalars(
            select(MeasurementChannel).where(MeasurementChannel.data_source_id == source)
        ):
            for position, row_index in enumerate(channel.row_index):
                code = channel.quality[position] if channel.quality else 0
                read[(channel.column_name, row_index)] = (
                    channel.value[position],
                    CHANNEL_QUALITY_CODES[code],
                )
        overrides = db.scalars(
            select(MeasurementPointOverride)
            .join(CurationAction, CurationAction.id == MeasurementPointOverride.curation_action_id)
            .where(
                MeasurementPointOverride.data_source_id == source,
                CurationAction.status == "applied",
            )
            .order_by(CurationAction.created_at, CurationAction.id)
        ).all()
        for override in overrides:
            cell = (override.column_name, override.row_index)
            value, quality = read[cell]
            read[cell] = (
                value if override.value is None else override.value,
                override.quality or quality,
            )
    assert curated
    assert read == curated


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

    action_id = curation.mark(kind, _cell(source_id, GLUCOSE, 0), _cell(source_id, OD, 1))

    assert _overrides(action_id) == [
        (source_id, GLUCOSE, 0, quality, None),
        (source_id, OD, 1, quality, None),
    ]
    _assert_overrides_give_curated_rows(source_id)


@pytest.mark.integration
def test_edit_overrides_the_value_and_leaves_the_quality_alone(ingested):
    payload, curation = ingested
    source_id = payload["data_source_id"]
    curation.mark("mark-suspect", _cell(source_id, OD, 1))

    action_id = curation.edit(_cell(source_id, OD, 1), 0.5)

    assert _overrides(action_id) == [(source_id, OD, 1, None, 0.5)]
    assert _curated(source_id, OD, 1) == ("suspect", 0.5)
    _assert_overrides_give_curated_rows(source_id)


@pytest.mark.integration
def test_note_and_remap_hold_no_override(ingested):
    payload, curation = ingested
    source_id = payload["data_source_id"]

    note_id = curation.post(
        "measurements/deviation-note",
        measurement_ids=[_cell(source_id, GLUCOSE, 0)],
        note="Foam at the probe",
    )
    remap = _remap_column(source_id, "The third column is a temperature probe")

    assert _overrides(note_id) == []
    assert _overrides(str(remap.id)) == []
    _assert_overrides_give_curated_rows(source_id)


@pytest.mark.integration
def test_latest_applied_action_wins_each_field(ingested):
    payload, curation = ingested
    source_id = payload["data_source_id"]
    target = _cell(source_id, GLUCOSE, 0)

    curation.mark("mark-invalid", target)
    curation.edit(target, 14.0)
    curation.mark("mark-suspect", target)
    curation.edit(target, 14.5)

    assert _curated(source_id, GLUCOSE, 0) == ("suspect", 14.5)
    _assert_overrides_give_curated_rows(source_id)


@pytest.mark.integration
def test_reversal_overrides_both_fields_with_what_it_restored(ingested):
    payload, curation = ingested
    source_id = payload["data_source_id"]
    target = _cell(source_id, GLUCOSE, 0)
    curation.mark("mark-invalid", target)
    edit_id = curation.edit(target, 14.0)
    curation.mark("mark-suspect", target)

    reversal_id = curation.reverse(edit_id)

    assert _overrides(reversal_id) == [(source_id, GLUCOSE, 0, "bad", 13.0)]
    assert _curated(source_id, GLUCOSE, 0) == ("bad", 13.0)
    _assert_overrides_give_curated_rows(source_id)


@pytest.mark.integration
def test_reprocess_keeps_the_rows_of_a_replayed_action(ingested):
    payload, curation = ingested
    source_id = payload["data_source_id"]
    mark_id = curation.mark("mark-invalid", _cell(source_id, GLUCOSE, 0))
    edit_id = curation.edit(_cell(source_id, OD, 1), 0.5)
    reversal_id = curation.reverse(curation.edit(_cell(source_id, GLUCOSE, 1), 16.0))

    _reprocess_with(source_id, SHIFTED_VALUES_CSV)

    assert _overrides(mark_id) == [(source_id, GLUCOSE, 0, "bad", None)]
    assert _overrides(edit_id) == [(source_id, OD, 1, None, 0.5)]
    assert _overrides(reversal_id) == [(source_id, GLUCOSE, 1, "good", 15.0)]
    assert _curated(source_id, GLUCOSE, 0) == ("bad", 20.0)
    _assert_overrides_give_curated_rows(source_id)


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
        "mark-invalid", _cell(source_id, GLUCOSE, 0), _cell(source_id, GLUCOSE, 1)
    )
    kept_id = curation.edit(_cell(source_id, OD, 0), 0.2)
    rows = _overrides(action_id)
    assert len(rows) == 2

    _reprocess_with(source_id, without_a_target)

    assert _overrides(action_id) == []
    assert _overrides(kept_id) == [(source_id, OD, 0, None, 0.2)]
    _assert_overrides_give_curated_rows(source_id)

    _reprocess_with(source_id, SOURCE_CSV)

    assert _overrides(action_id) == rows
    _assert_overrides_give_curated_rows(source_id)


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
        "mark-invalid", _cell(source_a, GLUCOSE, 0), _cell(source_b, GLUCOSE, 1)
    )

    _reprocess_with(source_a, WITHOUT_GLUCOSE_CSV, filename="source-a.csv")

    assert _overrides(action_id) == [(source_b, GLUCOSE, 1, "bad", None)]
    for source_id in (source_a, source_b):
        _assert_overrides_give_curated_rows(source_id)


@pytest.mark.integration
def test_point_without_a_source_cell_gets_no_row(ingested):
    payload, curation = ingested
    source_id = payload["data_source_id"]
    with SessionLocal() as db:
        sibling = _measurement_for_source_cell(
            db, source_id=source_id, column_name=GLUCOSE, row_index=0
        )
        manual = Measurement(
            id=uuid4(),
            workspace_id=INGEST_WORKSPACE_ID,
            run_id=sibling.run_id,
            measurement_type_id=sibling.measurement_type_id,
            time_hours=9.0,
            value_numeric=11.0,
        )
        db.add(manual)
        db.commit()
        manual_id, sibling_id = str(manual.id), str(sibling.id)

    mark_id = curation.mark("mark-invalid", manual_id, sibling_id)
    edit_id = curation.edit(manual_id, 12.0)
    reversal_id = curation.reverse(edit_id)

    assert _overrides(mark_id) == [(source_id, GLUCOSE, 0, "bad", None)]
    assert _overrides(edit_id) == []
    assert _overrides(reversal_id) == []
    with SessionLocal() as db:
        manual = db.get(Measurement, UUID(manual_id))
        assert (manual.quality, manual.value_numeric) == ("bad", 11.0)
    _assert_overrides_give_curated_rows(source_id)
