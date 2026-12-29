"""Previewing and splitting a staged file of stacked blocks (#2054)."""

from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import MeasurementChannel
from tests.layout_profile_fixtures import HOURS, document, value
from tests.planning_fixtures import planning as planning
from tests.source_file_split_fixtures import (
    _drain,
    _outcome,
    _split,
    _staged,
)
from tests.source_file_split_fixtures import (
    splitting as splitting,
)

pytestmark = pytest.mark.integration

STACKED = b"""[Info]
Version,5.3

[Well A01]
Time (h),OD 600
0,0.1
1,0.2

[Well A02]
Time (h),OD 600
0,0.5
1,0.6
2,0.7

[Events]
"""
BLOCKS = {
    "read": [{"marker": "[Well A01]", "series": "A01"}, {"marker": "[Well A02]", "series": "A02"}],
    "unread": ["[Events]", "[Info]"],
}


def test_a_split_reads_each_read_block_into_its_own_run(splitting):
    client, engine = splitting
    staged_id = _staged(client, STACKED)
    layout = document(["Time (h)", "OD 600"], [HOURS, value()], blocks=BLOCKS)

    listed = client.post(f"/api/source-files/{staged_id}/series", json={"layout_profile": layout})
    rows = [{"series": well, "new_run_name": f"Well {well}"} for well in ("A01", "A02")]
    split = _split(client, staged_id, rows, layout={"layout_profile": layout})

    assert listed.status_code == 200, listed.text
    assert listed.json()["series"] == [
        {"label": "A01", "row_count": 2},
        {"label": "A02", "row_count": 3},
    ]
    assert split.status_code == 202, split.text
    _drain(engine, 2)
    outcome = _outcome(client, split.json()["result"]["id"])
    assert [(entry["series"], entry["status"]) for entry in outcome["series"]] == [
        ("A01", "completed"),
        ("A02", "completed"),
    ]
    with Session(engine) as db:
        readings = {
            entry["series"]: sorted(
                val
                for channel in db.scalars(
                    select(MeasurementChannel).where(
                        MeasurementChannel.run_id == UUID(entry["run"]["id"])
                    )
                ).all()
                for val in channel.value
            )
            for entry in outcome["series"]
        }
    assert readings == {"A01": pytest.approx([0.1, 0.2]), "A02": pytest.approx([0.5, 0.6, 0.7])}


def test_a_preview_reads_the_selected_block_and_counts_the_lines_outside_it(splitting):
    client, _ = splitting
    staged_id = _staged(client, STACKED)
    layout = document(["Time (h)", "OD 600"], [HOURS, value()], blocks=BLOCKS)

    response = client.post(
        f"/api/source-files/{staged_id}/preview",
        json={"layout_profile": {**layout, "series": {"select": "A02"}}, "timezone": None},
    )

    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["refusal"] is None
    assert [series["record_count"] for series in preview["series"]] == [3]
    accounting = preview["accounting"]
    assert (accounting["total_rows"], accounting["preamble_rows"]) == (15, 1)
    assert (accounting["header_row"], accounting["rows_read"]) == (10, 3)
    assert accounting["rows_outside_block"] == 10
