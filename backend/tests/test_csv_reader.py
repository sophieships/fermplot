"""The structural CSV read both the assay and the screening parsers share."""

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
