"""A layout whose header stands at two rows of one sheet, refused in review and at ingestion (#2285)."""

from uuid import UUID

import pytest
from sqlalchemy.orm import Session

from app.db.database import engine
from app.models.domain import MeasurementChannel
from tests.layout_profile_fixtures import HOURS, profile, value
from tests.unit_resolution_support import create_run
from tests.upload_fixtures import _ingest, _previewed, _promoted, _staged
from tests.upload_fixtures import previewing as previewing
from tests.workbook_fixtures import one_sheet, sheet_profile

pytestmark = pytest.mark.integration

HEADER = ["Time (h)", "Temp (°C)"]
FIRST = [[0, 30.5], [1, 31.0], [2, 31.5], [3, 32.0]]
SECOND = [[0, 20.5], [1, 21.0], [2, 21.5], [3, 22.0]]
ROWS = [HEADER, *FIRST, [], HEADER, *SECOND]
CSV = "".join(",".join(str(cell) for cell in row) + "\n" for row in ROWS).encode()
CASES = {
    "csv": ("export.csv", CSV, profile(HEADER, [HOURS, value()])),
    "xlsx": ("Run 7.xlsx", one_sheet(ROWS), sheet_profile(HEADER, [HOURS, value()])),
}
NAMED = "Rows 1 and 7 hold the layout profile's header."


@pytest.mark.parametrize("case", sorted(CASES))
def test_a_header_chosen_at_its_second_row_is_refused_and_neither_block_is_stored(
    previewing, client, case
):
    filename, data, layout = CASES[case]
    staged_id = _staged(client, previewing, filename, data)
    chosen = client.get(
        f"/api/source-files/{staged_id}/inspection", params={"header_row": 7}, headers=previewing
    )
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["proposal"]["fields"]["header.find"] == HEADER

    preview = _previewed(client, previewing, staged_id, layout, "UTC")

    refusal = preview["refusal"]
    assert (refusal["code"], refusal["context"]["rows"], refusal["message"]) == (
        "layout_header_repeated",
        [1, 7],
        NAMED,
    )
    assert preview["series"] == []

    job_id = _promoted(client, previewing, staged_id, layout, "UTC", create_run(case))
    _ingest(refusal="Rows 1 and 7")

    job = client.get(f"/api/ingestions/{job_id}", headers=previewing).json()
    assert (job["status"], job["error_code"], job["safe_error_message"]) == (
        "dead_letter",
        "layout_header_repeated",
        NAMED,
    )
    with Session(engine) as db:
        stored = db.query(MeasurementChannel).filter(
            MeasurementChannel.ingestion_job_id == UUID(job_id)
        )
        assert stored.count() == 0
