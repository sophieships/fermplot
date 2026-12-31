"""Controller reset review in the layout reader and the published import."""

import json
from datetime import UTC, datetime
from io import BytesIO
from zipfile import ZipFile

import pytest

from app.core.digests import sha256_hex
from app.core.layout_profile import answer, execute, propose
from app.core.layout_profile.grammar import canonical_json, parse_profile
from tests.unit_resolution_support import create_run
from tests.upload_fixtures import _ingest, _previewed, _promoted, _staged
from tests.upload_fixtures import previewing as previewing

UPLOADED = datetime(2026, 1, 2, tzinfo=UTC)
FACTORY = b"Timestamp,pH\n01/01/2000 00:00:10,7.2\n01/01/2000 00:01:10,7.3\n"


def _choose(data, prompt, start):
    layout = json.loads(canonical_json(answer(propose(data), {})))
    layout["clock_review"] = {
        "sha256": sha256_hex(data),
        "row": prompt["row"],
        "recorded_at": prompt["recorded_at"],
        "start_at": start,
    }
    return parse_profile(json.dumps(layout))


def _review(data):
    result = execute(data, answer(propose(data), {}), timezone="UTC", uploaded_at=UPLOADED)
    assert result["error_code"] == "clock_review_required"
    return result["error_context"]


def test_only_the_reset_segment_moves_and_replay_preserves_source_time():
    data = (
        b"Timestamp,pH\n2026-01-01T00:01:00Z,7\n2000-01-01T00:00:10Z,7.1\n"
        b"2000-01-01T00:01:10Z,7.2\n"
    )
    prompt = _review(data)
    assert (prompt["row"], prompt["previous"]) == (3, "2026-01-01T00:01:00+00:00")
    layout = _choose(data, prompt, "2026-01-01T00:02:00Z")
    result = execute(data, layout, timezone="UTC", uploaded_at=UPLOADED)
    records = result["raw_records"]
    assert [record["ts_utc"] for record in records] == [
        datetime(2026, 1, 1, 0, minute, tzinfo=UTC) for minute in (1, 2, 3)
    ]
    assert records[1]["time_raw"] == "2000-01-01T00:00:10Z"
    assert execute(data, layout, timezone="UTC")["raw_records"] == records
    other = data.replace(b"7.2", b"7.3")
    assert (
        execute(other, layout, timezone="UTC", uploaded_at=UPLOADED)["error_code"]
        == "clock_review_required"
    )


@pytest.mark.parametrize("year", [2000, 2003])
def test_confirmed_archival_dates_are_preserved(year):
    data = f"Timestamp,pH\n{year}-06-03T12:00:00Z,7\n{year}-06-03T13:00:00Z,7.1\n".encode()
    layout = _choose(data, _review(data), None)
    result = execute(
        data, parse_profile(canonical_json(layout)), timezone="UTC", uploaded_at=UPLOADED
    )
    assert result["raw_records"][0]["ts_utc"] == datetime(year, 6, 3, 12, tzinfo=UTC)
    assert result["metadata"]["accounting"]["clock_review"]["shift_seconds"] == 0


def test_a_day_after_upload_is_inclusive_and_a_dst_fold_is_not_a_reset():
    data = (
        b"Timestamp,pH\n2005-01-01T00:00:00+01:00,6\n2025-11-02T01:55:00-04:00,7\n"
        b"2025-11-02T01:05:00-05:00,7.1\n2026-01-03T00:00:00Z,8\n"
    )
    layout = answer(propose(data), {})
    assert execute(data, layout, timezone="UTC", uploaded_at=UPLOADED)["success"]
    assert _review(data + b"2026-01-03T00:00:01Z,9\n")["row"] == 6


@pytest.mark.integration
def test_a_corrected_file_carries_its_review_from_preview_to_run_and_export(previewing, client):
    staged = _staged(client, previewing, "restarted.csv", FACTORY)
    first = _previewed(client, previewing, staged, answer(propose(FACTORY), {}), "UTC")
    assert first["refusal"]["code"] == "clock_review_required"
    prompt = first["refusal"]["context"]
    assert (prompt["row"], prompt["previous"]) == (2, None)
    layout = _choose(FACTORY, prompt, "2026-01-01T00:02:00Z")
    preview = _previewed(client, previewing, staged, layout, "UTC")
    (series,) = preview["series"]
    assert series["first"]["ts_utc"] == "2026-01-01T00:02:00Z"
    assert series["last"]["ts_utc"] == "2026-01-01T00:03:00Z"
    review = preview["accounting"]["clock_review"]
    assert review["shift_seconds"] == 820540910
    assert review["recorded_at"] == "2000-01-01T00:00:10Z"
    run_id = create_run("Restored clock")
    _promoted(client, previewing, staged, layout, "UTC", run_id)
    _ingest()
    sources = client.get(f"/api/runs/{run_id}/data-sources", headers=previewing).json()
    (source,) = sources["data_sources"]
    assert source["clock_review"] == review
    bundle = client.get(f"/api/runs/{run_id}/export?include=timeseries", headers=previewing)
    assert bundle.status_code == 200, bundle.text
    with ZipFile(BytesIO(bundle.content)) as archive:
        (exported,) = json.loads(archive.read("manifest.json"))["clock_reviews"]
    assert exported["filename"] == "restarted.csv"
    assert {key: exported[key] for key in review} == review
