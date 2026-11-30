"""The cells of the rows a layout profile leaves unread, as a preview shows them (#2308)."""

import pytest

from tests.layout_profile_fixtures import HOURS, profile, value
from tests.upload_fixtures import _previewed, _staged
from tests.upload_fixtures import previewing as previewing
from tests.workbook_fixtures import one_sheet, sheet_profile

FIND = ["Strain", "Sample", "Time (h)", "Glucose (g/L)", "Ethanol (g/L)"]
TEXT = {"role": "unread", "reason": "text"}
COLUMNS = [TEXT, TEXT, HOURS, value(2), value(2)]
FEED = {"column": 1, "texts": ["BC12_Feed"]}
FEED_ROW = [None, "  BC12_Feed ", None, 410.5, 0]
PAST_THE_SAMPLE = 28
SHOWN_ROWS = 100
ONE_WIDEST_ROW = 4_096 * (200 + 1)
SHOWN = {
    "csv": ["", "  BC12_Feed ", "", "410.5", "0"],
    "xlsx": ["", "BC12_Feed", "", "410.5", "0"],
}


def _timed(first: int, last: int) -> list[list]:
    return [["BC12", f"BC12_{hour}", hour, 40 - hour / 2, hour / 4] for hour in range(first, last)]


def _file(kind: str, rows: list[list]) -> tuple[str, bytes]:
    if kind == "xlsx":
        return "fedbatch.xlsx", one_sheet([FIND, *rows])
    lines = [",".join("" if cell is None else str(cell) for cell in row) for row in rows]
    return "fedbatch.csv", "\n".join([",".join(FIND), *lines, ""]).encode()


def _layout(kind: str):
    if kind == "xlsx":
        return sheet_profile(FIND, COLUMNS, unread_rows=FEED)
    return profile(FIND, COLUMNS, unread_rows=FEED)


@pytest.mark.integration
@pytest.mark.parametrize("kind", ["csv", "xlsx"])
def test_a_preview_shows_an_unread_row_past_the_sample_with_its_row_and_cells(
    kind, previewing, client
):
    rows = _timed(0, 30)
    rows[2:2] = [FEED_ROW]
    rows[PAST_THE_SAMPLE - 2 : PAST_THE_SAMPLE - 2] = [FEED_ROW]
    name, data = _file(kind, rows)
    staged_id = _staged(client, previewing, name, data)

    inspection = client.get(f"/api/source-files/{staged_id}/inspection", headers=previewing)
    preview = _previewed(client, previewing, staged_id, _layout(kind), "UTC")

    assert preview["refusal"] is None
    sample = {line["row"]: line["cells"] for line in inspection.json()["sample"]}
    assert max(sample) < PAST_THE_SAMPLE
    accounting = preview["accounting"]
    assert accounting["unread_row_numbers"] == [4, PAST_THE_SAMPLE]
    assert accounting["unread_sample"] == [
        {"row": 4, "cells": sample[4]},
        {"row": PAST_THE_SAMPLE, "cells": SHOWN[kind]},
    ]


@pytest.mark.integration
def test_a_text_that_labels_more_rows_than_are_shown_shows_only_the_first(previewing, client):
    feeds = SHOWN_ROWS + 50
    name, data = _file("csv", [*_timed(0, 2), *[FEED_ROW] * feeds, *_timed(2, 4)])
    staged_id = _staged(client, previewing, name, data)

    preview = _previewed(client, previewing, staged_id, _layout("csv"), "UTC")

    accounting = preview["accounting"]
    assert accounting["rows_unread"] == len(accounting["unread_row_numbers"]) == feeds
    shown = accounting["unread_sample"]
    assert [line["row"] for line in shown] == accounting["unread_row_numbers"][:SHOWN_ROWS]
    assert all(line["cells"] == SHOWN["csv"] for line in shown)


def _room(line: dict) -> int:
    return sum(len(cell) + 1 for cell in line["cells"])


@pytest.mark.integration
def test_the_shown_rows_stop_before_their_cells_outgrow_one_row_of_the_widest_table(
    previewing, client
):
    notes = [f"note {n:02d} " + "x" * 200 for n in range(45)]
    find = [*FIND, *(f"Note {n}" for n in range(len(notes)))]
    columns = [*COLUMNS, *[TEXT] * len(notes)]
    timed = [[*row, *[""] * len(notes)] for row in _timed(0, 4)]
    feeds = [[*FEED_ROW, *notes] for _ in range(SHOWN_ROWS)]
    lines = [
        ",".join("" if cell is None else str(cell) for cell in row)
        for row in [*timed[:2], *feeds, *timed[2:]]
    ]
    data = "\n".join([",".join(find), *lines, ""]).encode()
    staged_id = _staged(client, previewing, "notes.csv", data)

    preview = _previewed(
        client, previewing, staged_id, profile(find, columns, unread_rows=FEED), "UTC"
    )

    accounting = preview["accounting"]
    shown = accounting["unread_sample"]
    assert 0 < len(shown) < SHOWN_ROWS
    assert [line["row"] for line in shown] == accounting["unread_row_numbers"][: len(shown)]
    used = sum(_room(line) for line in shown)
    assert used <= ONE_WIDEST_ROW < used + _room(shown[0])
