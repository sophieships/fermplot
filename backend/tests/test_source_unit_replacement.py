"""A long table can change a tag's unit while keeping its header."""

import pytest

from app.db.database import SessionLocal, engine
from app.models.domain import DataSource, IngestionJob, MeasurementChannel
from tests.ingestion_job_fixtures import ingestion_job_loop
from tests.layout_profile_fixtures import HOURS, TAG, profile, value
from tests.source_change_fixtures import _confirm, _review
from tests.unit_resolution_support import (
    choose_mapping_and_reprocess,
    create_run,
    keyed,
    mapping_for,
    stored_unit_values,
)
from tests.upload_fixtures import _ingest, _promoted, _staged
from tests.upload_fixtures import previewing as previewing

pytestmark = [pytest.mark.integration, pytest.mark.core]

LAYOUT = profile(
    ["Time (h)", "Tag", "Value", "Unit"],
    [HOURS, TAG, value(), {"role": "unit"}],
    shape="long",
    units="none",
)
HEADER = b"Time (h),Tag,Value,Unit\n"
MILLIGRAMS = HEADER + b"0,Glucose,1000,mg/L\n1,Glucose,2000,mg/L\n"


def _read(client, headers, data):
    run = create_run("Glucose export")
    staged = _staged(client, headers, "reader.csv", data)
    _promoted(client, headers, staged, LAYOUT, "UTC", run)
    _ingest()
    return run


@pytest.fixture
def confirmed_grams(client, previewing):
    run = _read(client, previewing, HEADER + b"0,Glucose,1,g/L\n1,Glucose,2,g/L\n")
    source = str(mapping_for(run, "Glucose").data_source_id)
    choose_mapping_and_reprocess(
        client,
        previewing["Authorization"],
        run,
        "Glucose",
        source,
        {"measurement_type_code": "glucose"},
    )
    return run, source


def test_fresh_export_converts_milligrams_to_grams(client, previewing):
    run = _read(client, previewing, MILLIGRAMS)
    assert stored_unit_values(run, "glucose") == ({"g/L"}, [1.0, 2.0])


def test_replacement_refuses_a_changed_unit_on_a_confirmed_tag(client, previewing, confirmed_grams):
    run, source = confirmed_grams
    staged = _staged(client, previewing, "new.csv", MILLIGRAMS)
    preview = client.post(
        f"/api/data-sources/{source}/change/preview",
        headers=previewing,
        json={"action": "replace", "staged_file_id": staged},
    )
    assert preview.status_code == 409, preview.text
    assert preview.json()["detail"]["code"] == "source_layout_changed"
    assert stored_unit_values(run, "glucose") == ({"g/L"}, [1.0, 2.0])


def test_queued_unit_change_publishes_no_points_and_allows_restore(
    client, previewing, confirmed_grams
):
    run, source = confirmed_grams
    path = f"/api/data-sources/{source}/change"
    data = HEADER + b"".join(
        f"{i / 1000:.6f},Glucose,1000.000,mg/L\n".encode() for i in range(50_001)
    )
    staged = _staged(client, previewing, "new.csv", data)
    body, _ = _review(client, previewing, path, "replace", staged_file_id=staged)
    _confirm(client, keyed(previewing), path, body)
    assert ingestion_job_loop(engine).run_once()
    with SessionLocal() as db:
        original = db.get_one(DataSource, source)
        job = db.query(IngestionJob).filter_by(data_source_id=original.replaced_by_id).one()
        assert job.status == "dead_letter"
        assert job.error_detail is not None and job.error_detail["code"] == "source_layout_changed"
        assert db.query(MeasurementChannel).filter_by(run_id=run).count() == 0

    restore, _ = _review(client, previewing, path, "restore")
    _confirm(client, keyed(previewing), path, restore)
    assert stored_unit_values(run, "glucose") == ({"g/L"}, [1.0, 2.0])
