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
    assert [r["affects_calculations"] for r in review["changes"]] == [True, True, True]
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


def _multi(text):
    return {
        "filename": "log.csv",
        "content": b64encode(("Time,Event,Run\n" + text).encode()).decode(),
        "columns": {"time": 0, "label": 1, "run": 2, "clock": {"kind": "elapsed", "unit": "h"}},
    }


def test_new_batch_with_same_name_preserves_omitted_runs_and_ignores_archived_names(logbook):
    client, headers, path = logbook
    second = create_run("V2")
    archived = create_run("V3")
    response = client.delete(
        f"/api/runs/{archived}", params={"change_reason": "cleanup"}, headers=keyed(headers)
    )
    assert response.status_code == 200
    third = create_run("V3")
    fourth = create_run("V4")
    first = _multi("0,Inoculation,V1\n2,Harvest,V2")
    _apply(logbook, first, _preview(logbook, first))
    next_file = _multi("1,Transfer,V3\n3,Temperature shift,V4")
    changes = _preview(logbook, next_file)
    assert [(r["run_name"], r["keep"]) for r in changes["changes"]] == [
        ("V3", None),
        ("V4", None),
        ("V1", "Kept because this run is not in the file"),
        ("V2", "Kept because this run is not in the file"),
    ]
    assert [r["affects_calculations"] for r in changes["changes"]] == [True, True, False, False]
    _apply(logbook, next_file, changes)
    assert [
        client.get(f"{run}/events", headers=headers).json()["events"][0]["event_kind"]
        for run in [path, f"/api/runs/{second}", f"/api/runs/{third}", f"/api/runs/{fourth}"]
    ] == ["inoculation", "final_harvest", "transfer", "temperature_shift"]
    assert client.get(f"/api/runs/{archived}/events", headers=headers).json()["events"] == []


def test_skips_disable_row_matching_and_empty_notes_allow_removal(logbook):
    client, headers, path = logbook
    original = _csv("0,Inoculation\n2,Harvest")
    _apply(logbook, original, _preview(logbook, original))
    partial = _csv("bad,Inoculation\n1,Transfer")
    preview = _preview(logbook, partial)
    assert [(r["action"], r["keep"]) for r in preview["changes"]] == [
        ("new", None),
        ("gone", "Kept because some rows were skipped"),
        ("gone", "Kept because some rows were skipped"),
    ]
    _apply(logbook, partial, preview)
    corrected = _csv("0,Inoculation\n1,Transfer\n2,")
    _apply(logbook, corrected, _preview(logbook, corrected))
    events = client.get(f"{path}/events", headers=headers).json()["events"]
    assert [event["event_type"] for event in events] == ["Inoculation", "Transfer"]


def test_other_sources_at_the_same_instant_are_kept(logbook):
    client, headers, path = logbook
    manual = client.post(
        f"{path}/events",
        json={"event_type": "Inoculation", "event_ts_utc": "2026-01-01T00:00:00Z"},
        headers=keyed(headers),
    )
    assert manual.status_code == 201
    file = _csv("2026-01-01T01:00:00+01:00,Inoculation\n2026-01-01T01:00:00Z,IPTG")
    file["columns"]["clock"] = {"kind": "timestamp", "format": "iso8601"}
    file["kinds"] = {"IPTG": "induction"}
    preview = _preview(logbook, file)
    assert [r["keep"] is not None for r in preview["changes"]] == [True, False]
    revision = _apply(logbook, file, preview)
    renamed = {**file, "filename": "copy.csv", "kinds": {}}
    repeat = _preview(logbook, renamed)
    assert all("another source" in r["keep"] for r in repeat["changes"])
    assert _apply(logbook, renamed, repeat) == revision
    assert client.get(f"{path}/events", headers=headers).json()["total"] == 2


@pytest.mark.parametrize("separator", ["/", "."])
def test_decisive_date_rejects_wrong_order_even_on_an_empty_note(logbook, separator):
    client, headers, path = logbook
    file = _csv("03/04/2026 09:00,Transfer\n13/04/2026 10:00,".replace("/", separator))
    file["timezone"] = "Europe/Berlin"
    clock = {"kind": "timestamp", "format": "month_first"}
    file["columns"]["clock"] = clock
    rejected = client.post(f"{path}/event-import/preview", json=file, headers=headers)
    assert rejected.status_code == 422, rejected.text
    assert "Row 3 requires day first" in rejected.json()["detail"]["message"]
    clock["format"] = "day_first"
    review = _preview(logbook, file)
    assert review["changes"][0]["after"]["instant"] == "2026-04-03T07:00:00Z"


def test_unrepresentable_hours_are_reported_before_an_origin_is_declared(logbook):
    client, headers, path = logbook
    file = _csv("1e30,Transfer\n-1,Inoculation")
    review = _preview(logbook, file)
    assert review["skipped"] == [{"row": 2, "reason": "Time is out of range"}]
    _apply(logbook, file, review)
    result = client.patch(
        path,
        json={"origin_ts_utc": "2026-04-01T00:00:00Z", "change_reason": "correction"},
        headers=keyed(headers),
    )
    assert result.status_code == 200, result.text


def test_corrected_label_cannot_duplicate_a_hand_classified_event(logbook):
    client, headers, path = logbook
    file = _csv("0,Inoc")
    revision = _apply(logbook, file, _preview(logbook, file))
    event = client.get(f"{path}/events", headers=headers).json()["events"][0]
    edit = client.patch(
        f"{path}/events/{event['id']}",
        headers={**keyed(headers), "If-Match": f'"run:{path.split("/")[-1]}:{revision}"'},
        json={"event_kind": "inoculation", "change_reason": "correction"},
    )
    assert edit.status_code == 200, edit.text
    corrected = _csv("0,Inoculation")
    review = _preview(logbook, corrected)
    assert review["changes"][0]["keep"] == "Kept manual edit"
    _apply(logbook, corrected, review)
    events = client.get(f"{path}/events", headers=headers).json()["events"]
    assert [(row["event_type"], row["event_kind"]) for row in events] == [("Inoc", "inoculation")]


def test_corrected_label_cannot_duplicate_a_row_kept_after_a_bad_time(logbook):
    client, headers, path = logbook
    original = _csv("0,inoculation")
    _apply(logbook, original, _preview(logbook, original))
    changed = _csv("0,Inoculation\nbad,Harvest")
    review = _preview(logbook, changed)
    assert review["changes"][0]["keep"] == "Kept because some rows were skipped"
    _apply(logbook, changed, review)
    assert client.get(f"{path}/events", headers=headers).json()["total"] == 1


def test_unassigned_events_at_the_same_instant_are_distinct_by_label(logbook):
    client, headers, path = logbook
    instant = "2026-01-02T00:00:00Z"
    manual = client.post(
        f"{path}/events",
        headers=keyed(headers),
        json={"event_type": "Foaming", "event_ts_utc": instant},
    )
    assert manual.status_code == 201
    file = _csv(f"{instant},Foaming\n{instant},Added vitamins")
    file["columns"]["clock"] = {"kind": "timestamp", "format": "iso8601"}
    _apply(logbook, file, _preview(logbook, file))
    events = client.get(f"{path}/events", headers=headers).json()["events"]
    assert sorted(e["event_type"] for e in events) == ["Added vitamins", "Foaming"]


def test_fewer_repeated_labels_do_not_take_the_linked_occurrence(logbook):
    client, headers, path = logbook
    file = _csv("2,Feed\n4,Feed\n6,Feed")
    _apply(logbook, file, _preview(logbook, file))
    before = client.get(f"{path}/events", headers=headers).json()["events"]
    phase = client.post(
        f"{path}/phases",
        headers=keyed(headers),
        json={"phase_type": "feed", "start_event_id": before[0]["id"]},
    )
    assert phase.status_code == 201, phase.text
    changed = _csv("4.5,Feed\n6,Feed")
    _apply(logbook, changed, _preview(logbook, changed))
    after = client.get(f"{path}/events", headers=headers).json()["events"]
    assert [e["source"]["hours"] for e in after] == [2, 4.5, 6]
    assert [e["id"] for e in after] == [e["id"] for e in before]


def test_new_inoculation_shows_other_log_and_time_without_changing_it(logbook):
    client, headers, path = logbook
    file = _csv("0,Inoculation")
    _apply(logbook, file, _preview(logbook, file))
    copy = {**_csv("0.5,Inoculation"), "filename": "log (1).csv"}
    (change,) = _preview(logbook, copy)["changes"]
    assert change["action"] == "new"
    existing = change["existing_inoculation"]
    assert existing["event_type"] == "Inoculation"
    assert (existing["source"]["filename"], existing["source"]["hours"]) == ("log.csv", 0)
    assert client.get(f"{path}/events", headers=headers).json()["total"] == 1


@pytest.mark.parametrize(
    ("order", "text"), [("day_first", "13/04/2026"), ("month_first", "04/13/2026")]
)
def test_refuse_excel_dates_mixed_with_local_text_dates(logbook, order, text):
    client, headers, path = logbook
    data = workbook(
        {
            "Log": Sheet(
                [
                    ["Date", "Event"],
                    [datetime.fromisoformat("2026-03-04T00:00"), "Inoculation"],
                    [text, "Harvest"],
                ]
            )
        }
    )
    file = {
        "filename": "log.xlsx",
        "sheet": "Log",
        "timezone": "UTC",
        "content": b64encode(data).decode(),
        "columns": {"time": 0, "label": 1, "clock": {"kind": "timestamp", "format": order}},
    }
    response = client.post(f"{path}/event-import/preview", headers=headers, json=file)
    assert response.status_code == 422, response.text
    message = response.json()["detail"]["message"]
    assert "Row 2 has an Excel date and row 3 has a text date" in message
    assert "use all Excel dates or all text dates" in message


def test_ambiguous_run_name_explains_why_previous_events_stay(logbook):
    file = _multi("0,Inoculation,V1")
    _apply(logbook, file, _preview(logbook, file))
    create_run("V1")
    review = _preview(logbook, file)
    assert "2 matches" in review["skipped"][0]["reason"]
    assert review["changes"][0]["keep"] == "Kept because multiple active runs have this name"


def test_take_out_and_restore_an_event_file_keeps_handwritten_events(logbook):
    client, headers, path = logbook
    assert client.post(
        f"{path}/events", headers=keyed(headers), json={"event_type": "Hand note"}
    ).is_success
    body = _csv("0,Inoculation\n2,Harvest")
    _apply(logbook, body, _preview(logbook, body))
    source = client.get(f"{path}/data-sources", headers=headers).json()["data_sources"][0]
    change = f"/api/data-sources/{source['id']}/change"
    for action, count in [("remove", 1), ("restore", 3)]:
        review = client.post(change + "/preview", headers=headers, json={"action": action}).json()
        assert review["impact"]["events"] == 2
        assert client.post(
            change,
            headers=keyed(headers),
            json={"action": action, "review": review["review"], "change_reason": "correction"},
        ).is_success
        assert len(client.get(f"{path}/events", headers=headers).json()["events"]) == count
