"""Inspecting a staged workbook lists its sheets and drafts from the table a person chose."""

import pytest

from tests.upload_fixtures import _staged
from tests.upload_fixtures import previewing as previewing
from tests.workbook_fixtures import Sheet, chart_tab, workbook

pytestmark = pytest.mark.integration

VESSEL = ["Time (h)", "Temp (°C)", "pH"]
ROWS = [[hour, round(36.5 + hour / 20, 2), round(7.2 - hour / 100, 2)] for hour in range(40)]
OFFLINE = [["Time (h)", "OD600"], *([hour * 8, round(0.2 * hour + 0.1, 2)] for hour in range(5))]
README = Sheet([["About this export"], ["Columns are hourly readings"]])
VESSEL_TABLE = {
    "header_row": 1,
    "header_rows": 1,
    "units_row": False,
    "last_row": 41,
    "first_column": "A",
    "last_column": "C",
    "timed": True,
}


def _sheet(name: str, rows: int, columns: int, **fields: object) -> dict[str, object]:
    found = {"kind": "worksheet", "hidden": False, "unlikely": None, "tables": [], "refusal": None}
    return {"name": name, "rows": rows, "columns": columns, **found, **fields}


def _inspect(client, headers, staged_id: str, **choice: object):
    return client.get(f"/api/source-files/{staged_id}/inspection", params=choice, headers=headers)


def test_a_staged_workbook_lists_its_sheets_and_groups_and_drafts_a_likely_table(
    previewing, client
):
    sheets = {
        "Readme": README,
        "Vessel 1": Sheet([VESSEL, *ROWS]),
        "Vessel 2": Sheet([VESSEL, *ROWS]),
    }
    data = chart_tab(workbook({**sheets, "Chart1": Sheet([["x"]])}), 4)
    staged_id = _staged(client, previewing, "Run 7.xlsx", data)

    response = _inspect(client, previewing, staged_id)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["sheets"] == [
        _sheet("Readme", 2, 1, unlikely="name"),
        _sheet("Vessel 1", 41, 3, tables=[VESSEL_TABLE]),
        _sheet("Vessel 2", 41, 3, tables=[VESSEL_TABLE]),
        _sheet("Chart1", 0, 0, kind="chart"),
    ]
    assert body["groups"] == [["Vessel 1", "Vessel 2"]]
    assert (body["container"], body["header_row"], body["refusal"]) == (
        {"kind": "workbook", "sheet": "Vessel 1", "header_rows": 1},
        1,
        None,
    )
    assert body["sample"][:2] == [
        {"row": 1, "cells": VESSEL},
        {"row": 2, "cells": ["0", "36.5", "7.2"]},
    ]
    assert body["proposal"]["questions"] == []
    assert sorted(channel["channel"] for channel in body["channels"]) == ["Temp (°C)", "pH"]


def test_sheet_and_header_row_inspect_again_from_the_table_a_person_chose(previewing, client):
    data = workbook({"Vessel 1": Sheet([*OFFLINE, [], VESSEL, *ROWS]), "Vessel 2": Sheet(OFFLINE)})
    staged_id = _staged(client, previewing, "Run 7.xlsx", data)

    drafted = _inspect(client, previewing, staged_id).json()
    offline = _inspect(client, previewing, staged_id, header_row=1).json()
    second = _inspect(client, previewing, staged_id, sheet="Vessel 2").json()

    question = drafted["proposal"]["questions"][0]
    assert (question["id"], question["kind"]) == ("q1", "table")
    assert [(o["id"], o["table"], bool(o["sets"])) for o in question["options"]] == [
        ("t1", {"sheet": "Vessel 1", "header_row": 8}, True),
        ("t2", {"sheet": "Vessel 1", "header_row": 1}, False),
        ("t3", {"sheet": "Vessel 2", "header_row": 1}, False),
    ]
    assert (drafted["header_row"], drafted["proposal"]["fields"]["header.find"]) == (8, VESSEL)
    assert (offline["header_row"], offline["proposal"]["fields"]["header.find"]) == (
        1,
        ["Time (h)", "OD600"],
    )
    assert [q["kind"] for q in offline["proposal"]["questions"]] == []
    assert (second["container"]["sheet"], second["proposal"]["questions"]) == ("Vessel 2", [])


@pytest.mark.parametrize(
    ("filename", "choice", "code", "context"),
    [
        ("Run 7.xlsx", {"sheet": "Vessel 9"}, "layout_sheet_not_found", {"sheet_count": 3}),
        ("Run 7.xlsx", {"sheet": "Chart1"}, "layout_sheet_not_found", {"kind": "chart"}),
        (
            "Run 7.xlsx",
            {"sheet": "Vessel 1", "header_row": 99},
            "layout_header_row_out_of_range",
            {"header_row": 99, "rows": 41},
        ),
        ("export.csv", {"sheet": "Vessel 1"}, "layout_sheet_not_found", {"sheets": []}),
        ("export.csv", {"header_row": 99}, "layout_header_row_out_of_range", {"rows": 41}),
    ],
    ids=["unknown_sheet", "chart_tab", "row_past_sheet", "csv_sheet", "row_past_file"],
)
def test_a_choice_the_file_does_not_have_is_refused(
    previewing, client, filename, choice, code, context
):
    if filename.endswith(".xlsx"):
        sheets = {"Readme": README, "Chart1": Sheet([["x"]]), "Vessel 1": Sheet([VESSEL, *ROWS])}
        content = chart_tab(workbook(sheets), 2)
    else:
        content = "\n".join(",".join(map(str, row)) for row in [VESSEL, *ROWS]).encode()
    staged_id = _staged(client, previewing, filename, content)

    response = _inspect(client, previewing, staged_id, **choice)

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["code"] == code
    assert {key: detail[key] for key in context} == context


def test_a_header_row_below_one_is_an_invalid_request(previewing, client):
    staged_id = _staged(client, previewing, "Run 7.xlsx", workbook({"Vessel 1": Sheet(OFFLINE)}))

    response = _inspect(client, previewing, staged_id, header_row=0)

    assert response.status_code == 422, response.text
    assert response.json() == {
        "detail": {
            "code": "invalid_source_file_request",
            "message": "Check the request fields and try again.",
        }
    }


@pytest.mark.parametrize("name", ["S" * 32, ""], ids=["too_long", "empty"])
def test_a_sheet_whose_name_no_layout_can_hold_is_listed_unread_and_never_drafted(
    previewing, client, name
):
    data = workbook({name: Sheet([VESSEL, *ROWS]), "Vessel 1": Sheet([VESSEL, *ROWS])})
    staged_id = _staged(client, previewing, "Run 8.xlsx", data)

    response = _inspect(client, previewing, staged_id)

    assert response.status_code == 200, response.text
    body = response.json()
    unread = body["sheets"][0]
    assert (unread["name"], unread["tables"], unread["unlikely"]) == (name, [], "unreadable")
    assert (unread["refusal"]["code"], unread["refusal"]["context"]["failure"]) == (
        "layout_workbook_invalid",
        "sheet_name",
    )
    assert (body["container"]["sheet"], body["refusal"]) == ("Vessel 1", None)


def test_inspection_refuses_a_default_sheet_over_the_name_limit(previewing, client):
    name = "S" * 32
    staged_id = _staged(
        client, previewing, "Long sheet.xlsx", workbook({name: Sheet([VESSEL, *ROWS])})
    )

    inspected = _inspect(client, previewing, staged_id)

    assert inspected.status_code == 200, inspected.text
    refusal = inspected.json()["refusal"]
    assert (refusal["code"], refusal["context"].get("sheet")) == ("layout_workbook_invalid", name)
    assert refusal["context"]["failure"] == "sheet_name"
    assert name in refusal["message"]


def test_a_workbook_with_no_table_of_readings_names_why_until_a_header_row_is_chosen(
    previewing, client
):
    notes = [["Vessel", "Status"], *([f"V{n}", "ok"] for n in range(6))]
    staged_id = _staged(client, previewing, "Notes.xlsx", workbook({"Notes": Sheet(notes)}))

    drafted = _inspect(client, previewing, staged_id).json()
    chosen = _inspect(client, previewing, staged_id, header_row=1).json()

    assert (drafted["refusal"]["code"], drafted["proposal"], drafted["channels"]) == (
        "layout_not_tabular",
        None,
        [],
    )
    assert drafted["refusal"]["context"] == {"reason": "no_header"}
    assert (chosen["refusal"], chosen["header_row"]) == (None, 1)
    assert chosen["proposal"]["fields"]["header.find"] == ["Vessel", "Status"]
