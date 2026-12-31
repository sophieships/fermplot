"""Controller reset review in the layout reader and the published import."""

import json
from datetime import UTC, datetime, timedelta
from io import BytesIO
from zipfile import ZipFile

import pytest

from app.core.digests import sha256_hex
from app.core.layout_profile import (
    LayoutRefusal,
    answer,
    execute,
    preview_samples,
    propose,
    select_series,
)
from app.core.layout_profile.grammar import canonical_json, parse_profile
from tests.layout_profile_fixtures import (
    HOURS,
    SAMPLE_CODE,
    SERIES_KEY,
    analyte,
    document,
    profile,
    timestamp,
    value,
)
from tests.planning_fixtures import planning as planning
from tests.source_file_split_fixtures import _counts, _split
from tests.source_file_split_fixtures import splitting as splitting
from tests.unit_resolution_support import create_run, keyed
from tests.upload_fixtures import (
    _approved_revision,
    _ingest,
    _previewed,
    _promoted,
    _staged,
)
from tests.upload_fixtures import previewing as previewing

UPLOADED = datetime(2026, 1, 2, tzinfo=UTC)
FACTORY = b"Timestamp,pH\n01/01/2000 00:00:10,7.2\n01/01/2000 00:01:10,7.3\n"


def _choose(data, prompt, start):
    layout = json.loads(canonical_json(answer(propose(data), {})))
    layout["clock_review"] = {
        "sha256": sha256_hex(data),
        "row": prompt["row"],
        "column": prompt["column"],
        "recorded_at": prompt["recorded_at"],
        "uploaded_at": prompt["uploaded_at"],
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


def test_recovered_clock_ends_the_shift_and_a_second_reset_needs_another_file():
    recovered = b"Timestamp,pH\n2000-01-01T00:00Z,6\n2026-01-01T00:01Z,7\n"
    reviewed = _choose(recovered, _review(recovered), "2026-01-01T00:00Z")
    rows = execute(recovered, reviewed, timezone="UTC", uploaded_at=UPLOADED)["raw_records"]
    assert rows[-1]["ts_utc"] == datetime(2026, 1, 1, 0, 1, tzinfo=UTC)
    repeated = recovered + b"2000-01-01T00:02Z,8\n"
    reviewed = _choose(repeated, _review(repeated), "2026-01-01T00:00Z")
    assert (
        execute(repeated, reviewed, timezone="UTC", uploaded_at=UPLOADED)["error_code"]
        == "clock_reset_repeated"
    )


def test_confirming_an_archive_does_not_confirm_a_future_date():
    data = b"Timestamp,pH\n2003-01-01T00:00Z,6\n2099-01-01T00:01Z,7\n"
    result = execute(data, _choose(data, _review(data), None), timezone="UTC", uploaded_at=UPLOADED)
    assert result["error_code"] == "clock_reset_repeated"


def test_shift_is_validated_to_the_end_of_the_segment():
    result = execute(
        FACTORY,
        _choose(FACTORY, _review(FACTORY), "2026-01-03T00:00Z"),
        timezone="UTC",
        uploaded_at=UPLOADED,
    )
    assert result["error_code"] == "timestamp_calendar_invalid"
    assert result["error_context"]["row"] == 3


def test_two_clocks_only_shift_the_confirmed_column_in_the_upload_zone():
    data = b"Timestamp,pH,Date,OD\n2000-01-01T00:00Z,6,2026-01-01T01:00Z,1\n"
    layout = profile(
        ["Timestamp", "pH", "Date", "OD"], [timestamp(), value(), timestamp(), value(2)]
    )
    doc = json.loads(canonical_json(layout))
    doc["clock_review"] = dict(
        sha256=sha256_hex(data),
        column=0,
        row=2,
        recorded_at="2000-01-01T00:00Z",
        uploaded_at=UPLOADED.isoformat(),
        start_at="2026-01-01T01:00",
    )
    rows = execute(
        data, parse_profile(json.dumps(doc)), timezone="Europe/Paris", uploaded_at=UPLOADED
    )["raw_records"]
    assert [r["ts_utc"] for r in rows] == [datetime(2026, 1, 1, h, tzinfo=UTC) for h in (0, 1)]


def test_alternating_vessels_share_the_source_clock_anchor():
    data = b"Timestamp,Vessel,pH\n2000-01-01T00:00Z,A,6\n2000-01-01T00:01Z,B,7\n2000-01-01T00:02Z,A,8\n2000-01-01T00:03Z,B,5\n"
    draft = propose(data)
    layout = answer(draft, {draft.questions[0].id: "1:A"})
    doc = json.loads(canonical_json(layout))
    doc["clock_review"] = dict(
        sha256=sha256_hex(data),
        column=0,
        row=2,
        recorded_at="2000-01-01T00:00Z",
        uploaded_at=UPLOADED.isoformat(),
        start_at="2026-01-01T00:00Z",
    )
    other = select_series(parse_profile(json.dumps(doc)), "B")
    rows = execute(data, other, timezone="UTC", uploaded_at=UPLOADED)["raw_records"]
    assert [r["ts_utc"] for r in rows] == [datetime(2026, 1, 1, 0, m, tzinfo=UTC) for m in (1, 3)]


def test_a_sample_table_also_checks_the_instrument_clock():
    data = b"Timestamp,Sample,Glucose (g/L)\n2000-01-01T00:00Z,S1,2\n"
    layout = profile(
        ["Timestamp", "Sample", "Glucose (g/L)"],
        [timestamp(), SAMPLE_CODE, analyte("glucose")],
        target="samples",
    )
    with pytest.raises(LayoutRefusal, match="Check the instrument clock"):
        preview_samples(data, layout, "UTC", limit=100, uploaded_at=UPLOADED)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("header", "example", "bad", "code"),
    [
        (
            "Timestamp,pH",
            "2025-01-02T00:00Z,7\n2025-01-02T01:00Z,7.1",
            "2000-01-02T00:00Z,7\n2000-01-02T01:00Z,7.1",
            "clock_review_required",
        ),
        (
            "Time (h),Sample ID,pH",
            "0,S1,7\n1,S2,7.1",
            "0,S1,7\n1,S2,7.1\n1,S2,8.1",
            "sample_results_conflict",
        ),
    ],
)
def test_batch_review_precedes_run_creation(previewing, client, header, example, bad, code):
    data = f"{header}\n{example}\n".encode()
    layout = answer(propose(data), {}).model_dump(mode="json")
    key = _staged(client, previewing, "example.csv", data)
    revision = _approved_revision(client, previewing, key, layout)[1]
    other = _staged(client, previewing, "unchecked.csv", f"{header}\n{bad}\n".encode())
    _previewed(client, previewing, other, parse_profile(json.dumps(layout)), "UTC")
    direct = client.post(
        "/api/upload",
        headers=keyed(previewing),
        data={"staged_file_id": other, "source_profile_revision_id": revision, "timezone": "UTC"},
    )
    assert direct.status_code == 422 and direct.json()["detail"]["code"] == code, direct.text
    plan = client.post(
        "/api/source-file-batches",
        headers=keyed(previewing),
        json={
            "source_profile_revision_id": revision,
            "rows": [{"source_file_id": other, "new_run_name": "Unchecked", "timezone": "UTC"}],
            "experiment_etags": {},
        },
    )
    assert plan.status_code == 201, plan.text
    batch_id = plan.json()["result"]["id"]
    response = client.post(f"/api/source-file-batches/{batch_id}/ingest", headers=previewing)
    assert response.status_code == 200, response.text
    (file,) = response.json()["files"]
    assert (file["status"], file["reason"]["code"], file["run"]) == ("failed", code, None)


@pytest.mark.parametrize("hours", [6, 144])
def test_later_promotion_and_replay_use_the_reviewed_cutoff(hours):
    data = b"Timestamp,pH\n2026-01-03T01:00:00Z,7\n2026-01-03T01:01:00Z,7.1\n"
    approved = _choose(data, _review(data), "2026-01-01T00:00Z")
    for uploaded in (UPLOADED, UPLOADED + timedelta(hours=hours), None):
        result = execute(data, approved, timezone="UTC", uploaded_at=uploaded)
        assert [r["ts_utc"] for r in result["raw_records"]] == [
            datetime(2026, 1, 1, 0, minute, tzinfo=UTC) for minute in (0, 1)
        ]


@pytest.mark.parametrize(("start", "year"), [(None, 2003), ("2026-01-01T00:00Z", 2026)])
def test_one_decision_covers_matching_clocks(start, year):
    data = b"Timestamp,pH,Date,OD\n2003-01-01T00:00Z,6,2003-01-01T01:00Z,1\n"
    layout = profile(
        ["Timestamp", "pH", "Date", "OD"], [timestamp(), value(), timestamp(), value(2)]
    )
    doc = json.loads(canonical_json(layout))
    doc["clock_review"] = dict(
        sha256=sha256_hex(data),
        column=0,
        row=2,
        recorded_at="2003-01-01T00:00Z",
        uploaded_at=UPLOADED.isoformat(),
        start_at=start,
    )
    rows = execute(data, parse_profile(json.dumps(doc)), timezone="UTC", uploaded_at=UPLOADED)[
        "raw_records"
    ]
    assert [r["ts_utc"] for r in rows] == [
        datetime(year, 1, 1, hour, tzinfo=UTC) for hour in (0, 1)
    ]


@pytest.mark.parametrize(
    "data",
    [
        b"Time (h),pH\n0,6\n2,7\n0,8\n",
        b"Timestamp,pH\n2025-01-01T00:00Z,6\n2025-01-01T02:00Z,7\n2025-01-01T01:00Z,8\n",
    ],
)
def test_restart_needs_a_run_column_or_a_split_at_the_named_row(data):
    (question,) = propose(data).questions
    assert [o.label for o in question.options] == [
        "Time goes back at row 4. Split the file there or add a column that names the run."
    ]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("encoding", "first", "second", "code"),
    [
        (timestamp(), "2025-01-01T00:00Z", "2000-01-01T00:00Z", "clock_review_required"),
        (HOURS, "0", "0", "sample_results_conflict"),
    ],
)
def test_only_selected_series_must_be_reviewed_before_split(
    splitting, encoding, first, second, code
):
    client, engine = splitting
    columns = ["Time", "Vessel", "Sample", "pH"]
    layout = document(
        columns, [encoding, SERIES_KEY, {"role": "unread", "reason": "comment"}, value()]
    )
    data = f"Time,Vessel,Sample,pH\n{first},A,S1,7\n{second},B,S1,6\n"
    if code == "sample_results_conflict":
        data += "0,B,S1,5\n"
    staged = _staged(client, {}, "split.csv", data.encode())
    rows = [{"series": label, "new_run_name": label} for label in ("A", "B")]
    before = _counts(engine)
    response = _split(client, staged, rows, layout={"layout_profile": layout})
    assert response.status_code == 422 and response.json()["detail"]["code"] == code, response.text
    assert _counts(engine) == before
    accepted = _split(client, staged, rows[:1], layout={"layout_profile": layout})
    assert accepted.status_code == 202, accepted.text


@pytest.mark.integration
def test_batch_admits_two_weeks_at_thirty_seconds_without_previewing_each_file(previewing, client):
    names = [
        "Time (s)",
        "pH",
        "OD600",
        "DO (%)",
        "Stirrer (rpm)",
        "Glucose (g/L)",
        "Temperature (C)",
        "Flow (L/h)",
        "Speed (rpm)",
    ]
    header = ",".join(names) + "\n"
    line = ",7.000000000000001" * 8 + "\n"
    example = (header + "0" + line + "30" + line).encode()
    layout = document(
        names,
        [{"role": "time", "time": {"kind": "elapsed", "unit": "s"}}, *[value() for _ in range(8)]],
    )
    staged = _staged(client, previewing, "example.csv", example)
    revision = _approved_revision(client, previewing, staged, layout)[1]
    data = (header + "".join(str(i * 30) + line for i in range(40320))).encode()
    large = _staged(client, previewing, "fourteen-days.csv", data)
    plan = client.post(
        "/api/source-file-batches",
        headers=keyed(previewing),
        json={
            "source_profile_revision_id": revision,
            "rows": [{"source_file_id": large, "new_run_name": "Fourteen days", "timezone": "UTC"}],
            "experiment_etags": {},
        },
    )
    assert plan.status_code == 201, plan.text
    batch_id = plan.json()["result"]["id"]
    response = client.post(f"/api/source-file-batches/{batch_id}/ingest", headers=previewing)
    assert response.json()["files"][0]["status"] == "ingesting", response.text
