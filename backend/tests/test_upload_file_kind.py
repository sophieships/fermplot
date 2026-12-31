"""The upload form's file-kind inference from a CSV header."""

from pathlib import Path

import pytest


def _infer(api_client, principal_factory, content: bytes):
    client = api_client(principal=principal_factory(), lifespan=False)
    return client.post(
        "/api/upload/file-kind",
        files={"file": ("sample.csv", content, "text/csv")},
    )


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (b"Time (h),pH,DO (%)\n0,7.0,40\n", "timeseries"),
        (b"\xef\xbb\xbfTimestamp,Temperature (C)\n2026-01-01T00:00:00Z,37\n", "timeseries"),
        (b"Time (h),pH,Time (h),OD600\n0,7.0,0,0.1\n", "timeseries"),
        (b"\n\nTime (h),pH\n0,7\n", "timeseries"),
        (
            b"sample_code,sample_time_hours,analyte,value,unit\nS-1,4,glucose,12.5,g/L\n",
            "assay",
        ),
        (b" Sample_Code ,Analyte,Value,Unit,Sample_Timestamp\n", "assay"),
        (b"sample_code,analyte,value,unit\nS-1,glucose,12.5,g/L\n", "assay"),
        (b"well,OD\nA1,0.1\nB1,0.2\n", "assay"),
    ],
)
def test_a_header_that_fits_one_parser_names_that_kind(
    api_client, principal_factory, content, expected
):
    response = _infer(api_client, principal_factory, content)

    assert response.status_code == 200
    assert response.json() == {"file_kind": expected}


@pytest.mark.parametrize(
    "content",
    [
        b"Time (h),DO (%),Quality\n0,43,192\n1,-999,0\n",
        b"Time (h),DO (%)\n0,44\n1,9999\n2,9999\n",
        b"Time (h),Vessel,pH\n0,1,7\n1,2,6\n",
        b"Time (h),Status,pH\n0,F1,7\n1,F2,6\n",
        b"Time (h),R1 pH,R2 pH\n0,7,6\n",
        b"Time (h),0,1\npH,7,6\n",
        b"Time (h),pH\n0,6\nTime (h),pH\n1,7\n",
        "Time (h),Temp (°C)\n0,37\n".encode("cp1252"),
        "Time (h);pH\n0;7,1\n".encode("utf-16"),
        b"batch,pH,OD600\nB1,7.0,0.1\n",
        b"Time (h),sample_code,sample_time_hours,analyte,value,unit\n",
        b"",
        b"\xff\xfe\x00\x01binary",
        b"\nsample_code,sample_time_hours,analyte,value,unit\nS-1,4,glucose,12.5,g/L\n",
        b"sample_code,sample_time_hours,analyte,value,unit",
    ],
)
def test_a_header_that_fits_both_parsers_or_neither_leaves_the_choice_open(
    api_client, principal_factory, content
):
    response = _infer(api_client, principal_factory, content)

    assert response.status_code == 200
    assert response.json() == {"file_kind": None}


@pytest.mark.parametrize(
    "clock",
    [
        "Elapsed time (h)",
        "EFT (h)",
        "Hours",
        "Day",
        "Culture day",
        "Collection date",
        "Sampling time",
        "collected_at",
        "SampleTime",
        "SampleDate",
        "SamplingTime",
        "CollectionTime",
        "ElapsedTime",
    ],
)
def test_sample_tables_with_possible_clocks_need_layout_review(
    api_client, principal_factory, clock
):
    data = f"Sample ID,{clock},OD600,Glucose (g/L)\nA,0,1,5\nB,4,2,3\n".encode()
    assert _infer(api_client, principal_factory, data).json() == {"file_kind": None}


@pytest.mark.parametrize(
    "date", ["2000-01-01T00:00:00Z", "01/01/2000 00:00:10", "2099-05-01T00:00:00Z"]
)
def test_a_suspect_controller_clock_opens_layout_review(api_client, principal_factory, date):
    data = f"Timestamp,pH\n2024-02-01T01:00:00Z,7\n{date},7.2\n".encode()
    assert _infer(api_client, principal_factory, data).json() == {"file_kind": None}


def test_only_the_start_of_the_file_is_read(api_client, principal_factory):
    header = b"sample_code,sample_time_hours,analyte,value,unit\n"
    body = b"S-1,4,glucose,12.5,g/L\n" * 10_000

    response = _infer(api_client, principal_factory, header + body)

    assert response.json() == {"file_kind": "assay"}


def test_a_header_cut_off_by_the_sample_limit_leaves_the_choice_open(api_client, principal_factory):
    header = b"x" * 65_527 + b",Time (h)_note,sample_code,sample_time_hours,analyte,value,unit\n"

    response = _infer(api_client, principal_factory, header + b"S-1,4,glucose,12.5,g/L\n")

    assert response.json() == {"file_kind": None}


@pytest.mark.parametrize(
    ("filename", "reader"),
    [
        ("roche_cedex_bioht_example04.txt", "cedex_bio_ht"),
        ("Beckman_Vi-Cell-XR_example07_instrumentOutput.txt", "vi_cell_xr"),
        ("chemometec_nucleoview_example01.csv", "nucleoview"),
    ],
)
def test_reader_selected_from_report_bytes(api_client, principal_factory, filename, reader):
    content = (Path(__file__).parent / "fixtures" / "analysers" / filename).read_bytes()
    assert _infer(api_client, principal_factory, content).json() == {
        "file_kind": None,
        "reader": reader,
    }


def test_unknown_report_version_only_suggests_reader(api_client, principal_factory):
    response = _infer(api_client, principal_factory, b"Vi-CELL XR 3.0\n")
    assert response.json() == {"file_kind": None, "suggestion": "vi_cell_xr"}


def test_large_cedex_report_ignores_incomplete_last_record(api_client, principal_factory):
    report = Path(__file__).parent / "fixtures" / "analysers" / "roche_cedex_bioht_example04.txt"
    header, row, *_ = report.read_bytes().splitlines(keepends=True)
    response = _infer(api_client, principal_factory, header + row * 700)
    assert response.json() == {"file_kind": None, "reader": "cedex_bio_ht"}
