"""Rows a layout profile declares unread by a label, such as a feed row with no time (#2110)."""

import json
from uuid import UUID

import pytest
from sqlalchemy.orm import Session

from app.core.layout_profile.adaptation import adapt
from app.core.layout_profile.executor import execute
from app.core.layout_profile.grammar import canonical_json, parse_profile
from app.core.layout_profile.proposal import Proposal, Question, answer
from app.core.layout_profile.proposer import propose
from app.core.layout_profile.refusal import LayoutRefusal
from app.core.layout_profile.samples import read_samples
from app.core.layout_profile.series_listing import list_series
from app.core.layout_profile.workbook_proposer import propose_workbook
from app.core.layout_profile.workbook_survey import survey_workbook
from app.db.database import engine
from app.models.domain import IngestionJob, MeasurementChannel
from app.services.ingestion_failure_messages import safe_failure_message
from tests.layout_profile_fixtures import (
    HOURS,
    SAMPLE_CODE,
    SERIES_KEY,
    analyte,
    document,
    profile,
    value,
)
from tests.unit_resolution_support import keyed
from tests.upload_fixtures import (
    _approved_revision,
    _ingest,
    _previewed,
    _staged,
)
from tests.upload_fixtures import (
    previewing as previewing,
)
from tests.upload_fixtures import (
    profiling as profiling,
)
from tests.workbook_fixtures import PERCENT, Cell, one_sheet, sheet_profile

TEXT = {"role": "unread", "reason": "text"}
FEED = {"column": 1, "texts": ["BC12_Feed"]}
STALE = {"column": 1, "texts": ["BC13_Feed", "BC12_Feed"]}
CSV_FIND = ["Strain", "Sample", "Time (h)", "Glucose (g/L)", "Ethanol (g/L)"]
CSV_COLUMNS = [TEXT, TEXT, HOURS, value(2), value(2)]
CSV_ROWS = [
    "BC12,BC12_1,0,40.1,0",
    "BC12,BC12_2,24,30.5,4.2",
    ",BC12_Feed,,400,0",
    "BC12,BC12_3,48,35,8.1",
    "BC12,BC12_4,72,20.2,12.5",
    ",BC12_Feed,,400,0",
]
XLSX_FIND = ["Strain", "Sample", "Time (h)", "HPLC (g/L) / Glucose", "HPLC (g/L) / Ethanol"]
XLSX_HEADER = [
    ["Strain", "Sample", "Time (h)", "HPLC (g/L)", None],
    [None, None, None, "Glucose", "Ethanol"],
]
XLSX_ROWS = [
    ["BC12", "BC12_1", 0, 40.1, 0],
    ["BC12", "BC12_2", 24, 30.5, 4.2],
    [None, "BC12_Feed", None, 400, 0],
    ["BC12", "BC12_3", 48, 35, 8.1],
    ["BC12", "BC12_4", 72, 20.2, 12.5],
    [None, "BC12_Feed", None, 400, 0],
]
GLUCOSE = "Glucose (g/L)"
UNREAD_ROWS = {"csv": [4, 7], "xlsx": [5, 8]}
READ_ROW_INDICES = {"csv": {1, 2, 4, 5}, "xlsx": {2, 3, 5, 6}}
FEED_CELL = {"csv": {"row": 4}, "xlsx": {"row": 5, "cell": "'Vessel 1'!C5"}}
TWO_CLOCKS = [
    "Sample,Time (h),Time (min),Glucose (g/L),Ethanol (g/L)",
    "BC12_1,0,0,40.1,0",
    "BC12_2,24,1440,30.5,4.2",
    "BC12_Feed,,,400,0",
    "BC12_3,48,2880,35,8.1",
    "BC12_4,72,4320,20.2,12.5",
    "BC12_Feed,,,400,0",
]


def _csv(rows=CSV_ROWS) -> bytes:
    return "\n".join([",".join(CSV_FIND), *rows, ""]).encode()


def _xlsx(rows=XLSX_ROWS) -> bytes:
    return one_sheet([*XLSX_HEADER, *rows], merges=["D1:E1"])


def _layout(kind, **fields):
    if kind == "csv":
        return profile(CSV_FIND, CSV_COLUMNS, **fields)
    return sheet_profile(XLSX_FIND, CSV_COLUMNS, header_rows=2, **fields)


def _file(kind, extra=None) -> bytes:
    if kind == "csv":
        return _csv(CSV_ROWS + ([] if extra is None else [extra[0]]))
    return _xlsx(XLSX_ROWS + ([] if extra is None else [extra[1]]))


def _refused(data, layout):
    result = execute(data, layout, timezone=None)
    assert not result["success"]
    assert result["raw_records"] == []
    return result["error_code"], result["error_context"]


def _rows_add_up(result) -> bool:
    accounting = result["metadata"]["accounting"]
    counted = ("preamble_rows", "rows_read", "rows_excluded", "rows_unread", "blank_rows")
    header_rows = accounting.get("header_rows", 1)
    return sum(accounting[key] for key in counted) + header_rows == result["metadata"]["total_rows"]


@pytest.mark.parametrize("kind", ["csv", "xlsx"])
def test_without_unread_rows_a_feed_row_refuses_at_its_blank_time(kind):
    code, context = _refused(_file(kind), _layout(kind))

    assert code == "time_missing"
    assert {key: context[key] for key in FEED_CELL[kind]} == FEED_CELL[kind]
    assert (context["column"], context["value"]) == ("Time (h)", "")


@pytest.mark.parametrize("kind", ["csv", "xlsx"])
def test_listed_feed_rows_are_counted_unread_and_give_no_reading(kind):
    result = execute(_file(kind), _layout(kind, unread_rows=FEED), timezone=None)

    assert result["success"], result.get("error")
    assert {record["row_index"] for record in result["raw_records"]} == READ_ROW_INDICES[kind]
    assert len(result["raw_records"]) == 8
    accounting = result["metadata"]["accounting"]
    assert (accounting["rows_read"], accounting["rows_unread"]) == (4, 2)
    assert accounting["unread_row_numbers"] == UNREAD_ROWS[kind]
    assert _rows_add_up(result)


@pytest.mark.parametrize("kind", ["csv", "xlsx"])
def test_a_listed_text_no_row_holds_refuses_naming_the_column_and_the_text(kind):
    code, context = _refused(_file(kind), _layout(kind, unread_rows=STALE))

    assert code == "layout_unread_text_absent"
    assert context == {"column": "Sample", "column_position": 1, "text": "BC13_Feed"}
    assert safe_failure_message(code, context) == (
        "No row of the file holds 'BC13_Feed' in column 'Sample', a text the layout profile "
        "leaves unread."
    )


@pytest.mark.parametrize("kind", ["csv", "xlsx"])
def test_a_blank_time_in_a_row_not_listed_still_refuses(kind):
    extra = ("BC12,BC12_5,,18,13", ["BC12", "BC12_5", None, 18, 13])

    code, context = _refused(_file(kind, extra), _layout(kind, unread_rows=FEED))

    assert code == "time_missing"
    assert context["row"] == UNREAD_ROWS[kind][1] + 1


@pytest.mark.parametrize(
    ("cell", "code"),
    [
        (Cell("#DIV/0!", formula="1/0", error=True), "layout_cell_error"),
        (Cell(None, formula="A2*2"), "layout_formula_uncached"),
        (Cell(0.45, PERCENT), "layout_display_scaled"),
    ],
)
def test_a_workbook_cell_check_refuses_no_unread_row(cell, code):
    data = _xlsx([*XLSX_ROWS[:2], [None, "BC12_Feed", None, cell, 0], *XLSX_ROWS[3:]])

    refused, context = _refused(data, _layout("xlsx"))
    result = execute(data, _layout("xlsx", unread_rows=FEED), timezone=None)

    assert (refused, context["cell"]) == (code, "'Vessel 1'!D5")
    assert result["success"], result.get("error")
    assert result["metadata"]["accounting"]["unread_row_numbers"] == UNREAD_ROWS["xlsx"]


def test_a_text_matches_the_trimmed_cell_exactly_case_included():
    padded = _csv([*CSV_ROWS[:2], ", BC12_Feed ,,400,0", *CSV_ROWS[3:]])
    folded = _csv([*CSV_ROWS[:2], ",bc12_feed,,400,0", *CSV_ROWS[3:]])
    layout = _layout("csv", unread_rows=FEED)

    read = execute(padded, layout, timezone=None)
    code, context = _refused(folded, layout)

    assert read["metadata"]["accounting"]["unread_row_numbers"] == [4, 7]
    assert (code, context["row"]) == ("time_missing", 4)


def test_an_unread_row_is_not_read_for_its_series_key():
    columns = [SERIES_KEY, TEXT, HOURS, value(2), value(2)]
    plain = profile(CSV_FIND, columns, series="BC12")
    listed = profile(CSV_FIND, columns, series="BC12", unread_rows=FEED)

    code, context = _refused(_csv(), plain)
    result = execute(_csv(), listed, timezone=None)

    assert (code, context["row"]) == ("layout_series_key_missing", 4)
    assert result["metadata"]["accounting"]["rows_read"] == 4


def test_the_series_listing_counts_no_unread_row_and_refuses_a_stale_text():
    columns = [SERIES_KEY, TEXT, HOURS, value(2), value(2)]

    listed = list_series(_csv(), profile(CSV_FIND, columns, unread_rows=FEED))
    with pytest.raises(LayoutRefusal) as caught:
        list_series(_csv(), profile(CSV_FIND, columns, unread_rows=STALE))

    assert listed == [("BC12", 4)]
    assert caught.value.code == "layout_unread_text_absent"


def test_a_samples_read_leaves_the_listed_rows_unread():
    find = ["Strain", "Sample", "Time (h)", GLUCOSE]
    columns = [TEXT, SAMPLE_CODE, HOURS, analyte("glucose")]
    data = b"Strain,Sample,Time (h),Glucose (g/L)\nBC12,S1,0,40\n,BC12_Feed,,400\nBC12,S2,24,30\n"

    rows = read_samples(
        data, profile(find, columns, target="samples", unread_rows=FEED), timezone=None
    ).rows
    with pytest.raises(LayoutRefusal) as caught:
        read_samples(data, profile(find, columns, target="samples"), timezone=None)

    assert [(row.row_number, row.sample_code, row.value) for row in rows] == [
        (2, "S1", 40.0),
        (4, "S2", 30.0),
    ]
    assert caught.value.code == "time_missing"


def test_an_adapted_layout_names_the_unread_column_where_the_file_holds_it():
    reviewed = profile(CSV_FIND, CSV_COLUMNS, unread_rows=FEED)

    moved = adapt(reviewed, ["Note", *CSV_FIND], {0: TEXT})
    lacking = adapt(reviewed, ["Strain", "Time (h)", GLUCOSE, "Ethanol (g/L)"], {})

    assert moved.layout is not None and moved.layout.unread_rows is not None
    assert moved.layout.unread_rows.column == 2
    assert lacking.layout is None


@pytest.mark.parametrize(
    "unread_rows",
    [
        {"column": 5, "texts": ["BC12_Feed"]},
        {"column": -1, "texts": ["BC12_Feed"]},
        {"column": 1, "texts": []},
        {"column": 1, "texts": [""]},
        {"column": 1, "texts": [" BC12_Feed"]},
        {"column": 1, "texts": ["BC12_Feed", "BC12_Feed"]},
        {"column": 1, "texts": [f"Feed {index}" for index in range(101)]},
        {"column": 1, "texts": ["F" * 101]},
        {"column": 1, "texts": ["BC12_Feed"], "row": 4},
        {"column": "1", "texts": ["BC12_Feed"]},
    ],
)
def test_unread_rows_outside_the_grammar_are_refused(unread_rows):
    with pytest.raises(LayoutRefusal) as caught:
        parse_profile(json.dumps(document(CSV_FIND, CSV_COLUMNS, unread_rows=unread_rows)))

    assert caught.value.code == "layout_profile_invalid"


def test_unread_texts_have_one_canonical_order():
    texts = ["BC12_Feed", "BC13_Feed", "Air"]
    first = profile(CSV_FIND, CSV_COLUMNS, unread_rows={"column": 1, "texts": texts})
    second = profile(CSV_FIND, CSV_COLUMNS, unread_rows={"column": 1, "texts": texts[::-1]})

    assert canonical_json(first) == canonical_json(second)
    assert parse_profile(canonical_json(first)) == first


def _drafted(kind, data) -> Proposal:
    if kind == "csv":
        return propose(data)
    return propose_workbook(data, survey_workbook(data)).proposal


def _unread_question(proposal: Proposal) -> Question | None:
    return next((q for q in proposal.questions if q.kind == "unread_rows"), None)


def _answered(proposal: Proposal, unread: str):
    answers = {q.id: unread if q.kind == "unread_rows" else "unread" for q in proposal.questions}
    return answer(proposal, answers)


@pytest.mark.parametrize("kind", ["csv", "xlsx"])
def test_a_draft_asks_to_leave_out_the_rows_with_readings_and_no_time(kind):
    data = _file(kind)
    proposal = _drafted(kind, data)
    question = _unread_question(proposal)

    drafted = _answered(proposal, "unread")
    with pytest.raises(LayoutRefusal) as kept:
        _answered(proposal, "read")
    result = execute(data, drafted, timezone=None)

    assert question is not None and question.columns == (1,)
    assert [option.label for option in question.options] == [
        "Leave out rows labelled BC12_Feed",
        "Read rows labelled BC12_Feed",
    ]
    assert [(cell.row, cell.text) for cell in question.evidence] == [
        (row, "BC12_Feed") for row in UNREAD_ROWS[kind]
    ]
    assert drafted == _layout(kind, unread_rows=FEED)
    assert result["metadata"]["accounting"]["unread_row_numbers"] == UNREAD_ROWS[kind]
    assert kept.value.code == "layout_answer_unreadable"


@pytest.mark.parametrize(
    ("rows", "refusal"),
    [
        ([*CSV_ROWS[:2], ",BC12_Feed,,,", *CSV_ROWS[3:5]], None),
        ([*CSV_ROWS, "BC12,BC12_Feed,96,10,15"], "time_missing"),
        ([*CSV_ROWS[:5], ",,,400,0"], "time_missing"),
        ([*CSV_ROWS[:5], ",99,,400,0"], "time_missing"),
    ],
    ids=["no reading without a time", "text of a timed row", "unlabelled", "numeric label"],
)
def test_no_rows_are_offered_unread_unless_one_text_column_labels_only_them(rows, refusal):
    data = _csv(rows)
    proposal = propose(data)

    result = execute(data, _answered(proposal, "unread"), timezone=None)

    assert [question.kind for question in proposal.questions] == ["identifier"]
    assert result.get("error_code") == refusal


def test_the_label_column_is_the_first_with_a_text_in_each_untimed_row_and_no_timed_row():
    lines = [
        "Note,Strain,Sample,Time (h),Glucose (g/L),Comment",
        ",BC12,BC12_1,0,40.1,",
        ",BC12,BC12_2,24,30.5,",
        ",BC12,BC12_3,48,35,",
        "feed,BC12,BC12_Feed,,400,fed",
        ",BC12,BC12_4,72,20.2,",
        ",BC12,BC13_Feed,,410,fed",
    ]

    question = _unread_question(propose("\n".join([*lines, ""]).encode()))

    assert question is not None and question.columns == (2,)
    assert question.options[0].sets == {
        "unread_rows": {"column": 2, "texts": ["BC12_Feed", "BC13_Feed"]}
    }
    assert [(cell.row, cell.text) for cell in question.evidence] == [
        (5, "BC12_Feed"),
        (7, "BC13_Feed"),
    ]


@pytest.mark.parametrize("past_the_table", [False, True])
def test_no_label_is_offered_that_a_row_past_the_workbook_table_holds(past_the_table):
    table = [
        ["Sample", "Time (h)", "pH", "OD"],
        ["S0", 0, 7.0, 5],
        ["S1", 1, 7.1, 6],
        ["Feed", None, 40, 50],
        ["S2", 2, 7.2, 7],
        ["S3", 3, 7.3, 8],
    ]
    second_block = [["Feed", "Time (h)", "pH", "OD"], [" Feed ", 4, 7.4, 9], ["S5", 5, 7.5, 10]]
    data = one_sheet([*table, *(second_block if past_the_table else [])])

    question = _unread_question(_drafted("xlsx", data))

    assert (question is None) == past_the_table


def test_a_note_past_the_workbook_table_that_repeats_the_label_still_lets_it_be_offered():
    header = ["Sample", "Time (h)", "pH", "OD", "Note"]
    body = [["S0", 0, 7.0, 5], ["S1", 1, 7.1, 6], ["Feed", None, 40, 50], ["S2", 2, 7.2, 7]]
    footer = [[], ["  Feed ", None, None, None, "End of run"]]
    data = one_sheet([header, *body, ["S3", 3, 7.3, 8], *footer])
    proposal = _drafted("xlsx", data)

    result = execute(data, _answered(proposal, "unread"), timezone=None)

    assert _unread_question(proposal) is not None
    assert result["metadata"]["accounting"]["unread_row_numbers"] == [4, 8]


@pytest.mark.parametrize("clock", ["1", "2"])
def test_rows_blank_in_every_clock_an_open_question_offers_are_asked_about(clock):
    data = "\n".join([*TWO_CLOCKS, ""]).encode()
    proposal = propose(data)
    chosen = {"time_column": clock, "unread_rows": "unread"}

    answers = {question.id: chosen[question.kind] for question in proposal.questions}
    result = execute(data, answer(proposal, answers), timezone=None)

    assert [question.kind for question in proposal.questions] == ["time_column", "unread_rows"]
    assert proposal.questions[1].options[0].sets == {
        "unread_rows": {"column": 0, "texts": ["BC12_Feed"]}
    }
    assert result["success"], result.get("error")
    assert {record["row_index"] for record in result["raw_records"]} == READ_ROW_INDICES["csv"]
    assert result["metadata"]["accounting"]["unread_row_numbers"] == UNREAD_ROWS["csv"]


@pytest.mark.integration
def test_an_inspection_asks_to_leave_out_the_feed_rows_it_shows(previewing, client):
    staged_id = _staged(client, previewing, "fedbatch.xlsx", _xlsx())

    response = client.get(f"/api/source-files/{staged_id}/inspection", headers=previewing)

    assert response.status_code == 200, response.text
    body = response.json()
    questions = body["proposal"]["questions"]
    (question,) = [question for question in questions if question["kind"] == "unread_rows"]
    assert question["options"][0]["sets"] == {"unread_rows": FEED}
    assert [cell["row"] for cell in question["evidence"]] == UNREAD_ROWS["xlsx"]
    assert {line["row"] for line in body["sample"]} >= set(UNREAD_ROWS["xlsx"])


@pytest.mark.integration
def test_a_preview_marks_the_unread_rows_and_reads_only_the_data_rows(previewing, client):
    staged_id = _staged(client, previewing, "fedbatch.csv", _csv())

    refused = _previewed(client, previewing, staged_id, _layout("csv"), "UTC")
    preview = _previewed(client, previewing, staged_id, _layout("csv", unread_rows=FEED), "UTC")

    assert refused["refusal"]["code"] == "time_missing"
    assert refused["refusal"]["message"] == (
        "Row 4, column 'Time (h)' has no time for the reading in column 'Glucose (g/L)'."
    )
    assert preview["refusal"] is None
    accounting = preview["accounting"]
    assert (accounting["rows_read"], accounting["rows_unread"]) == (4, 2)
    assert accounting["unread_row_numbers"] == [4, 7]
    glucose = next(series for series in preview["series"] if series["channel"] == GLUCOSE)
    assert glucose["record_count"] == 4
    assert (glucose["first"]["row"], glucose["last"]["row"]) == (2, 6)


@pytest.mark.integration
def test_an_upload_under_an_approved_revision_stores_the_data_rows_only(profiling, client):
    headers = profiling.session()
    layout = document(CSV_FIND, CSV_COLUMNS, unread_rows=FEED)
    staged_id = _staged(client, headers, "fedbatch.csv", _csv())
    _, revision_id = _approved_revision(client, headers, staged_id, layout)

    response = client.post(
        "/api/upload",
        data={"timezone": "UTC", "source_profile_revision_id": revision_id},
        files={"file": ("fedbatch.csv", _csv(), "text/csv")},
        headers=keyed(headers),
    )
    assert response.status_code == 202, response.text
    _ingest()

    with Session(engine) as db:
        job = db.get_one(IngestionJob, UUID(response.json()["job_id"]))
        stored = (
            db.query(MeasurementChannel).filter(MeasurementChannel.ingestion_job_id == job.id).all()
        )
        status = job.status
        rows = sorted(
            (row_idx, channel.column_name, val)
            for channel in stored
            for row_idx, val in zip(channel.row_index, channel.value, strict=True)
        )
    assert status == "completed"
    assert {row for row, _, _ in rows} == {1, 2, 4, 5}
    assert (1, GLUCOSE, 40.1) in rows and all(value != 400 for _, _, value in rows)
