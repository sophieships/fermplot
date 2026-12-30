"""The structural CSV read the assay parser uses."""

import pytest

from app.services.csv_reader import CsvStructureError, read_csv_document


def test_headers_normalize_bom_whitespace_and_case_but_keep_the_written_name():
    document = read_csv_document("﻿ Well ,Sample_Code\nA1,S-1\n")

    assert document.normalized_columns == ("well", "sample_code")
    assert document.original_columns == ("Well", "Sample_Code")


def test_a_repeated_header_names_both_positions():
    with pytest.raises(CsvStructureError) as caught:
        read_csv_document("well,sample,WELL\n")

    assert caught.value.code == "header_duplicate"
    assert (caught.value.name, caught.value.first_position, caught.value.position) == (
        "well",
        1,
        3,
    )


def test_an_empty_header_names_its_position():
    with pytest.raises(CsvStructureError) as caught:
        read_csv_document("well,   ,sample\n")

    assert (caught.value.code, caught.value.position) == ("header_empty", 2)


def test_a_file_with_no_header_row_is_named_as_such():
    with pytest.raises(CsvStructureError) as caught:
        read_csv_document("")

    assert caught.value.code == "header_missing"


def test_records_skip_blank_lines_and_keep_their_physical_line_number():
    document = read_csv_document("well,od\nA1,0.2\n\n   ,\nA2,0.3\n")

    assert document.records == ((2, ["A1", "0.2"]), (5, ["A2", "0.3"]))


def test_a_record_keeps_its_own_width_for_the_caller_to_judge():
    document = read_csv_document("well,od\nA1\nA2,0.3,extra\n")

    assert [cells for _, cells in document.records] == [["A1"], ["A2", "0.3", "extra"]]


@pytest.mark.parametrize(
    ("text", "row"),
    [
        ('well,note\nA1,"sticky\nA2,clear\nA3,clear\n', 2),
        ('well,note\nA1,"two\nlines"\n\nA2,"sticky\nA3,clear', 5),
        ('well,note\r\nA1,clear\r\nA2,"sticky\r\n', 3),
        ('well,note\nA1,"', 2),
        ('well,note\nA1,"5 mm ""ring""\n', 2),
        ('well,"note\nA1,clear\n', 1),
    ],
)
def test_a_quote_left_open_at_the_end_names_the_line_its_record_starts_on(text, row):
    with pytest.raises(CsvStructureError) as caught:
        read_csv_document(text)

    assert (caught.value.code, caught.value.row) == ("quote_unterminated", row)


@pytest.mark.parametrize(
    ("text", "row"),
    [
        ('well,note\nA1,"late draw\nA2,"on time"\nA3,clear\n', 2),
        ('well,note\r\nA1,clear\r\nA2,"late draw\r\nA3,"on time"\r\n', 3),
        ('well,note\nA1,"late draw\nA2,clear\nA3,"on time"', 2),
        ('well,note\nA1,"two\nlines"\n\nA2,"late draw\nA3,"on time"\n', 5),
        ('well,note\nA1,"late draw\nA2,"5"" tube"\nA3,clear\n', 2),
        ('well,"note\nA1,"on time"\nA2,clear\n', 1),
    ],
)
def test_a_quote_closed_by_a_later_row_names_the_line_its_record_starts_on(text, row):
    with pytest.raises(CsvStructureError) as caught:
        read_csv_document(text)

    assert (caught.value.code, caught.value.row) == ("quote_misplaced", row)


@pytest.mark.parametrize("ending", ["", "\n", "\r\n"])
@pytest.mark.parametrize(
    ("cell", "value"),
    [
        ('"first\nsecond"', "first\nsecond"),
        ('"first\r\nsecond"', "first\r\nsecond"),
        ('"first\n""second"", third"', 'first\n"second", third'),
        ('"5 mm ""ring"""', '5 mm "ring"'),
        ('""', ""),
        ('5" tube', '5" tube'),
        ('"5" tube', "5 tube"),
    ],
)
def test_closed_and_literal_quotes_read_to_the_end_of_the_file(cell, value, ending):
    document = read_csv_document(f"well,note\nA1,{cell}\nA2,{cell}{ending}")

    assert [cells for _, cells in document.records] == [["A1", value], ["A2", value]]
