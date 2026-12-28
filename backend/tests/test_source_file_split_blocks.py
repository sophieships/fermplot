"""A split must respect the measurement assignments reviewed for each block."""

from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import MeasurementChannel
from tests.layout_profile_fixtures import HOURS, document, value
from tests.planning_fixtures import planning as planning
from tests.source_file_split_fixtures import _counts, _drain, _outcome, _split, _staged
from tests.source_file_split_fixtures import splitting as splitting
from tests.upload_fixtures import _approved_revision

pytestmark = pytest.mark.integration


def test_a_split_cannot_reuse_duplicate_columns_from_an_unreviewed_block(splitting):
    client, engine = splitting
    layout = document(
        ["Time (h)", "pH", "Other"],
        [HOURS, value(), {"role": "unread", "reason": "other"}],
        series="A",
        blocks={"read": [{"marker": "A"}, {"marker": "B", "header": ["Time (h)", "pH", "pH"]}]},
    )
    data = b"A\nTime (h),pH,Other\n0,7,1\n\nB\nTime (h),pH,pH\n0,6,8\n"
    _, revision = _approved_revision(client, {}, _staged(client, data), layout)
    later = _staged(client, data.replace(b"6,8", b"8,6"))
    before = _counts(engine)
    refused = _split(
        client,
        later,
        [{"series": "B", "new_run_name": "Run B"}],
        layout={"source_profile_revision_id": revision},
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "source_profile_series_review_required"
    assert _counts(engine) == before


def test_a_column_moved_in_the_reviewed_block_cannot_switch_another_blocks_measurement(splitting):
    client, engine = splitting
    unread = {"role": "unread", "reason": "other"}
    layout = document(
        ["Time (h)", "Temp (C)", "Other (C)"],
        [HOURS, value(), unread],
        series="B",
        blocks={"read": [{"marker": "A"}, {"marker": "B", "header": ["Time (h)", "pH", "pH"]}]},
    )
    example = b"A\nTime (h),Temp (C),Other (C)\n0,30,99\n\nB\nTime (h),pH,pH\n0,6,8\n"
    profile_id, _ = _approved_revision(client, {}, _staged(client, example), layout)
    staged = _staged(client, example.replace(b"6,8", b"8,6"))
    moved = {**layout, "columns": [HOURS, unread, value()]}
    _, revision = _approved_revision(client, {}, staged, moved, profile_id=profile_id)
    under = {"source_profile_revision_id": revision}
    before = _counts(engine)

    refused = _split(client, staged, [{"series": "A", "new_run_name": "Run A"}], layout=under)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "source_profile_series_review_required"
    assert _counts(engine) == before

    split = _split(client, staged, [{"series": "B", "new_run_name": "Run B"}], layout=under)
    assert split.status_code == 202, split.text
    _drain(engine, 1)
    (entry,) = _outcome(client, split.json()["result"]["id"])["series"]
    assert entry["status"] == "completed"
    with Session(engine) as db:
        channels = db.scalars(
            select(MeasurementChannel).where(
                MeasurementChannel.ingestion_job_id == UUID(entry["job_id"])
            )
        ).all()
        assert [(channel.column_name, val) for channel in channels for val in channel.value] == [
            ("pH", 6)
        ]
