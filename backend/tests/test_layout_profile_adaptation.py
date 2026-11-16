"""A reviewed layout set against a file's header and adapted to the columns it holds."""

from app.core.layout_profile.adaptation import adapt, kept_rules, pair, settled_columns
from app.core.layout_profile.proposal import Option, Proposal, Question
from tests.layout_profile_fixtures import HOURS, TAG, profile, timestamp, value
from tests.workbook_fixtures import sheet_profile

UNREAD = {"role": "unread", "reason": "comment"}
TIDY = profile(["Time (h)", "pH", "DO (%)"], [HOURS, value(), value()])


def test_repeated_header_text_pairs_occurrence_by_occurrence() -> None:
    reviewed = ["Zeit", "pH", "Zeit", "DO"]
    header = ["Zeit", "Zeit", "DO", "Zeit"]

    assert pair(reviewed, header) == {0: 0, 1: 2, 2: 3}


def test_known_columns_keep_their_roles_where_the_file_moves_them() -> None:
    reviewed = profile(
        ["Time (h)", "pH", "Sample time (h)", "Glucose (g/L)"],
        [HOURS, value(0), HOURS, value(2)],
    )

    adapted = adapt(reviewed, ["Sample time (h)", "Glucose (g/L)", "Time (h)", "pH"], {})

    assert adapted.layout is not None
    assert adapted.layout.header.find == ("Sample time (h)", "Glucose (g/L)", "Time (h)", "pH")
    assert [column.model_dump(mode="json") for column in adapted.layout.columns] == [
        HOURS,
        value(0),
        HOURS,
        value(2),
    ]
    assert (adapted.known, adapted.new, adapted.absent) == (
        ("Sample time (h)", "Glucose (g/L)", "Time (h)", "pH"),
        (),
        (),
    )


def test_a_new_column_takes_the_drafted_role_and_an_absent_one_is_named() -> None:
    adapted = adapt(TIDY, ["Time (h)", "pH probe", "DO (%)", "Note"], {1: value(), 3: UNREAD})

    assert (adapted.known, adapted.new, adapted.absent) == (
        ("Time (h)", "DO (%)"),
        ("pH probe", "Note"),
        ("pH",),
    )
    assert adapted.layout is not None
    assert [column.model_dump(mode="json") for column in adapted.layout.columns] == [
        HOURS,
        value(),
        value(),
        UNREAD,
    ]


def test_every_other_field_is_the_reviewed_layouts() -> None:
    reviewed = profile(
        ["Datum", "pH"],
        [timestamp("dd.mm.yyyy hh:mm:ss"), value()],
        encoding="cp1252",
        delimiter="semicolon",
        decimal=",",
        missing=("--",),
    )

    adapted = adapt(reviewed, ["Datum", "pH", "DO"], {2: value()})

    assert adapted.layout is not None
    assert adapted.layout.model_dump(exclude={"header", "columns"}) == reviewed.model_dump(
        exclude={"header", "columns"}
    )


def test_a_known_reading_whose_time_column_is_gone_takes_the_drafted_role() -> None:
    adapted = adapt(TIDY, ["Elapsed (h)", "pH"], {0: HOURS, 1: value()})

    assert adapted.layout is not None
    assert adapted.new == ("Elapsed (h)",)
    assert [column.model_dump(mode="json") for column in adapted.layout.columns] == [
        HOURS,
        value(),
    ]


def test_no_layout_comes_back_while_a_new_columns_role_is_open() -> None:
    adapted = adapt(TIDY, ["Time (h)", "pH", "Feed"], {})

    assert adapted.new == ("Feed",)
    assert adapted.layout is None


def test_no_layout_comes_back_when_the_adapted_one_is_not_grammar_1() -> None:
    adapted = adapt(TIDY, ["Time (h)", "pH", "Feed"], {2: value(1)})

    assert adapted.new == ("Feed",)
    assert adapted.layout is None


def test_a_workbook_layout_takes_the_files_sheet() -> None:
    reviewed = sheet_profile(["Time (h)", "pH"], [HOURS, value()], sheet="Run 1")

    adapted = adapt(reviewed, ["Time (h)", "pH"], {}, sheet="Run 2")

    assert adapted.layout is not None
    assert adapted.layout.container.model_dump() == {
        "kind": "workbook",
        "sheet": "Run 2",
        "header_rows": 1,
    }


def test_known_headers_keep_their_channel_rules_and_a_long_table_keeps_every_rule() -> None:
    rules = {"pH": "ph rule", "DO (%)": "do rule", "Feed": "feed rule"}
    long = profile(["Time (h)", "Tag", "Value"], [HOURS, TAG, value()], shape="long", units="none")

    assert kept_rules(TIDY, rules, ["Time (h)", "pH", "Feed"]) == {
        "pH": "ph rule",
        "Feed": "feed rule",
    }
    assert kept_rules(long, rules, ["Time (h)"]) == rules


def test_a_column_a_question_offers_to_set_is_not_settled() -> None:
    question = Question("q1", "time_column", (2,), (Option("a", "A", {"columns.2": value(0)}),), ())
    proposal = Proposal(
        {"columns.0": HOURS, "columns.1": value(), "columns.2": value(1), "units": "none"},
        (question,),
        {},
    )

    assert settled_columns(proposal) == {0: HOURS, 1: value()}
