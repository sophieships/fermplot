"""An edited observation must retain its identity across controller exports."""

import pytest

from app.core.layout_profile import answer, propose
from app.db.database import SessionLocal
from app.models.domain import IngestionJob, MeasurementChannel, MeasurementPointOverride
from tests.source_change_fixtures import _confirm
from tests.unit_resolution_support import create_run, keyed
from tests.upload_fixtures import _ingest, _promoted, _staged
from tests.upload_fixtures import previewing as previewing

pytestmark = [pytest.mark.integration, pytest.mark.core]


def test_sample_and_instrument_quality_across_a_row_shift(client, previewing):
    run = create_run("Revised samples")
    header = b"Time (h),Sample ID,pH (pH),Quality\n"
    data = header + b"1,S1,7,Good\n2,S2,7.1,Good\n3,S3,7.2,Good\n"
    staged = _staged(client, previewing, "export.csv", data)
    job = _promoted(client, previewing, staged, answer(propose(data), {}), "UTC", run)
    _ingest()
    with SessionLocal() as db:
        source = str(db.get_one(IngestionJob, job).data_source_id)
    points = [
        {"data_source_id": source, "column_name": "pH (pH)", "row_index": i} for i in (1, 2, 3)
    ]
    _confirm(
        client,
        keyed(previewing),
        "/api/curation/measurements/mark-invalid",
        {"points": points, "reason": "Check probe", "change_reason": "data_curation"},
    )
    revised = header + b"0,S0,7,Good\n1,S9,7,Good\n2,S2,7.1,Questionable\n3,S3,7.2,Good\n"
    path = f"/api/data-sources/{source}/change"
    staged = _staged(client, previewing, "revision.csv", revised)
    change = {"action": "replace", "staged_file_id": staged}
    preview = client.post(path + "/preview", headers=previewing, json=change)
    assert preview.status_code == 200, preview.text
    diff = preview.json()["comparison"]
    assert (diff["same"], diff["added"], diff["missing"], diff["changed_count"]) == (1, 2, 1, 1)
    assert len(diff["left_behind"]) == 2
    _confirm(
        client,
        keyed(previewing),
        path,
        {**change, "review": preview.json()["review"], "change_reason": "correction"},
    )
    with SessionLocal() as db:
        channel = db.query(MeasurementChannel).one()
        overrides = db.query(MeasurementPointOverride).filter_by(
            data_source_id=channel.data_source_id
        )
        assert [(p.row_index, p.quality) for p in overrides] == [(4, "bad")]
