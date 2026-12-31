from base64 import b64encode
from datetime import datetime

import pytest

from tests.unit_resolution_support import create_run, ingest_session, keyed
from tests.workbook_fixtures import Sheet, workbook

pytestmark = pytest.mark.integration


@pytest.fixture
def logbook(requires_postgres, client):
    headers = {"Authorization": ingest_session()}
    return client, headers, f"/api/runs/{create_run('V1')}"


def _csv(text):
    return {
        "filename": "log.csv",
        "content": b64encode(("Elapsed (h),Notes\n" + text).encode()).decode(),
        "columns": {"time": 0, "label": 1, "clock": {"kind": "elapsed", "unit": "h"}},
    }


def _preview(logbook, body):
    client, headers, path = logbook
    response = client.post(f"{path}/event-import/preview", json=body, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _apply(logbook, body, preview):
    client, headers, path = logbook
    response = client.post(
        f"{path}/event-import", json={**body, "digest": preview["digest"]}, headers=keyed(headers)
    )
    assert response.status_code == 200, response.text
    return response.json()["result"]["data_revision"]


def test_review_negative_hours_aliases_order_plot_and_repeat(logbook):
    client, headers, path = logbook
    file = _csv("-1,Before\n0,Inoculation\n0,Start pump\n1,\nbad,Shift")
    preview = _preview(logbook, file)
    assert preview["kinds"] == {
        "Before": "unassigned",
        "Inoculation": "inoculation",
        "Start pump": "unassigned",
    }
    assert [r["row"] for r in preview["skipped"]] == [5, 6]
    assert client.get(f"{path}/events", headers=headers).json()["events"] == []
    file["kinds"] = {"Start pump": "feed_start"}
    review = _preview(logbook, file)
    assert [r["affects_calculations"] for r in review["changes"]] == [False, True, True]
    revision = _apply(logbook, file, review)
    again = _preview(logbook, _csv("-1,Before\n0,Inoculation\n0,Start pump\n1,\nbad,Shift"))
    assert [c["action"] for c in again["changes"]] == ["unchanged"] * 3
    assert _apply(logbook, file, again) == revision
    events = client.get(
        f"{path}/data?series_representation=acquisition-v2", headers=headers
    ).json()["events"]
    assert [(e["event_type"], e["event_kind"], e["source"]["row"]) for e in events] == [
        ("Before", "unassigned", 2),
        ("Inoculation", "inoculation", 3),
        ("Start pump", "feed_start", 4),
    ]
    changed = client.patch(
        path,
        json={"origin_ts_utc": "2026-01-01T09:00:00Z", "change_reason": "correction"},
        headers=keyed(headers),
    )
    assert changed.status_code == 200, changed.text
    events = client.get(f"{path}/events", headers=headers).json()["events"]
    assert events[0]["event_ts_utc"] == "2026-01-01T08:00:00Z"


def test_changes_keep_manual_edits_and_reject_stale_preview(logbook):
    client, headers, path = logbook
    created = client.post(
        f"{path}/events", headers=keyed(headers), json={"event_type": "Hand note"}
    )
    assert created.status_code == 201
    original = _csv("0,A\n1,B\n2,Harvest")
    revision = _apply(logbook, original, _preview(logbook, original))
    changed = _csv("0,A\n1.5,B\n\n3,C")
    stale = _preview(logbook, changed)
    assert [c["action"] for c in stale["changes"]] == ["unchanged", "changed", "new", "gone"]
    assert stale["changes"][-1]["affects_calculations"]
    event = stale["changes"][1]["event_id"]
    edit = client.patch(
        f"{path}/events/{event}",
        headers={**keyed(headers), "If-Match": f'"run:{path.split("/")[-1]}:{revision}"'},
        json={"event_kind": "induction", "change_reason": "correction"},
    )
    assert edit.status_code == 200, edit.text
    response = client.post(
        f"{path}/event-import", json={**changed, "digest": stale["digest"]}, headers=keyed(headers)
    )
    assert response.status_code == 409, response.text
    review = _preview(logbook, changed)
    assert review["changes"][1]["keep"] == "Kept manual edit"
    _apply(logbook, changed, review)
    events = client.get(f"{path}/events", headers=headers).json()["events"]
    assert {e["event_type"]: e["event_kind"] for e in events} == {
        "Hand note": "unassigned",
        "A": "unassigned",
        "B": "induction",
        "C": "unassigned",
    }


def test_excel_sheet_matches_run_names_and_places_local_times(logbook):
    client, headers, path = logbook
    second = create_run("V2")
    data = workbook(
        {
            "Cover": Sheet([["Log"]]),
            "Events": Sheet(
                [
                    ["Run", "Time", "Event"],
                    ["V2", datetime.fromisoformat("2026-01-01T10:00"), "Harvest"],
                    ["V1", "2026-01-01T09:00:00+02:00", "Feed start"],
                    ["V1", "2026-11-01T01:30:00", "DST"],
                    ["V3", "2026-01-01T10:00:00", "missing"],
                ]
            ),
        }
    )
    file = {"filename": "book.xlsx", "content": b64encode(data).decode()}
    assert _preview(logbook, file)["sheets"] == ["Cover", "Events"]
    file.update(
        sheet="Events",
        timezone="America/Los_Angeles",
        columns={
            "run": 0,
            "time": 1,
            "label": 2,
            "clock": {"kind": "timestamp", "format": "iso8601"},
        },
    )
    review = _preview(logbook, file)
    assert [r["row"] for r in review["skipped"]] == [4, 5]
    _apply(logbook, file, review)
    first = client.get(f"{path}/events", headers=headers).json()["events"]
    other = client.get(f"/api/runs/{second}/events", headers=headers).json()["events"]
    assert first[0]["event_kind"] == "feed_start"
    assert [e["event_ts_utc"] for e in first] == ["2026-01-01T07:00:00Z"]
    assert [(e["event_ts_utc"], e["source"]["sheet"], e["source"]["filename"]) for e in other] == [
        ("2026-01-01T18:00:00Z", "Events", "book.xlsx")
    ]
