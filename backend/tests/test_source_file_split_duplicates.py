"""Duplicate staged files and receipt recovery after a split."""

from uuid import UUID

import httpx2 as httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import DataSource, SourceFileSplitSeries
from tests.mcp_fixtures import lose_first_response
from tests.planning_fixtures import planning as planning
from tests.source_file_split_fixtures import _counts, _plate, _split
from tests.source_file_split_fixtures import splitting as splitting
from tests.upload_fixtures import _stage

pytestmark = pytest.mark.integration


def test_a_new_split_is_refused_after_a_lost_response_and_the_original_replays(splitting):
    client, engine = splitting
    content = _plate(["A01", "A02"])
    staged = _stage(client, {}, content=content, filename="original.csv", key="stage-original")
    assert staged.status_code == 201, staged.text
    staged_id = staged.json()["result"]["id"]

    rows = [{"series": "A01", "new_run_name": "Plate A01"}]
    lose_first_response(client, f"/source-files/{staged_id}/split")
    with pytest.raises(httpx.ReadTimeout, match="response lost"):
        _split(client, staged_id, rows, key="split-original")

    with Session(engine) as db:
        [source] = db.scalars(
            select(DataSource).where(DataSource.uploaded_file_id == UUID(staged_id))
        )
        receipt_id = db.scalar(
            select(SourceFileSplitSeries.receipt_id).where(
                SourceFileSplitSeries.data_source_id == source.id
            )
        )
        original = {
            "id": str(source.id),
            "name": "original.csv",
            "run_id": str(source.run_id),
            "status": "processing",
        }
    assert client.get(f"/api/source-files/{staged_id}").status_code == 404

    replay = _stage(client, {}, content=content, filename="original.csv", key="stage-original")
    assert replay.status_code == 201, replay.text
    assert replay.headers["Command-Replayed"] == "true"
    assert replay.json()["result"]["id"] == staged_id

    copied = _stage(client, {}, content=content, filename="original.csv", key="stage-copy")
    assert copied.status_code == 201, copied.text
    copy_id = copied.json()["result"]["id"]
    assert copy_id != staged_id
    detail = client.get(f"/api/source-files/{copy_id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["duplicate"] == "ingested"
    assert detail.json()["ingested_source"] == original
    assert detail.json()["imported_series"]["labels"] == ["A01"]

    before = _counts(engine)
    refused = _split(client, copy_id, [{"series": "A01", "new_run_name": "Copy A01"}])
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == {
        "code": "source_file_duplicate",
        "ingested_source": original,
    }
    assert _counts(engine) == before

    replay = _split(client, staged_id, rows, key="split-original")
    assert replay.status_code == 202, replay.text
    assert replay.headers["Command-Replayed"] == "true"
    assert replay.json()["result"]["id"] == str(receipt_id)
    assert _counts(engine) == before

    remaining = _split(
        client, copy_id, [{"series": "A02", "new_run_name": "Plate A02"}], key="remaining"
    )
    assert remaining.status_code == 202, remaining.text
    last = _stage(client, {}, content=content, filename="again.csv", key="stage-again").json()[
        "result"
    ]["id"]
    assert client.get(f"/api/source-files/{last}").json()["imported_series"]["labels"] == [
        "A01",
        "A02",
    ]
    assert _split(client, last, rows, key="split-repeat").status_code == 409
