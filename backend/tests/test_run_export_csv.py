"""Time-series CSV fields, series normalization, and member limits in streamed run exports."""

import csv
import io
import json

import numpy as np
import pytest

from app.services import measurement_channels, run_export, run_export_timeseries
from app.services.csv_safety import SafeCsvWriter
from tests.database_synchronization import _count_statements
from tests.run_export_fixtures import export_run as export_run


def _rows(archive, member):
    return list(csv.DictReader(io.StringIO(archive.read(member).decode(), newline="")))


@pytest.mark.integration
def test_embedded_delimiters_and_line_breaks_survive_interleaved_channels(export_run):
    first = export_run.channel([0, 2], [-1, 3], display='=A,"µ"\r\nB', column='value,"one"')
    export_run.channel([1], display="Second", reason="unit_evidence_unreviewed", joins=first)

    _, archive = export_run.bundle({"timeseries"})
    series = {row["series_key"]: row for row in _rows(archive, "series.csv")}
    rows = _rows(archive, "timeseries.csv")

    assert [series[row["series_key"]]["variable_display_name"] for row in rows] == [
        '\'=A,"µ"\r\nB',
        "Second",
        '\'=A,"µ"\r\nB',
    ]
    assert [row["value"] for row in rows] == ["-1.0", "1.0", "3.0"]
    assert rows[1]["ineligibility_reason"] == "unit_evidence_unreviewed"
    assert (series[rows[2]["series_key"]]["column_name"], rows[2]["source_row_index"]) == (
        'value,"one"',
        "1",
    )


@pytest.mark.integration
def test_multi_segment_series_key_deduplicates_chunks_and_splits_distinct_segments(
    export_run, monkeypatch
):
    monkeypatch.setattr(measurement_channels, "CHUNK_POINTS", 2)
    source = export_run.source()
    probe_a = export_run.channel(range(4), display="OD Probe A", source=source)
    export_run.channel([4], display="OD Probe B", column="od_b", source=source, joins=probe_a)
    other = export_run.channel([5], display="OD Probe A", joins=probe_a)
    export_run.channel([6], display="OD Probe A", column="od_alt", source=source, joins=probe_a)

    _, archive = export_run.bundle({"timeseries"})
    series_rows = _rows(archive, "series.csv")

    assert [row["series_key"] for row in series_rows] == ["s1", "s2", "s3", "s4"]
    assert [row["series_key"] for row in _rows(archive, "timeseries.csv")] == [
        *["s1"] * 4,
        "s2",
        "s3",
        "s4",
    ]
    by_key = {row["series_key"]: row for row in series_rows}
    assert by_key["s1"]["variable_display_name"] == "OD Probe A"
    assert by_key["s2"]["variable_display_name"] == "OD Probe B"
    assert by_key["s3"]["data_source_id"] == str(other.data_source_id)
    assert by_key["s4"]["column_name"] == "od_alt"
    assert len({row["series_id"] for row in series_rows}) == 1
    assert json.loads(by_key["s1"]["series_descriptor"])["unit_symbol"] == "AU"


@pytest.mark.integration
@pytest.mark.parametrize("chunk_points", [2, 100])
def test_timeseries_fast_path_matches_safe_csv_writer_byte_for_byte(
    export_run, monkeypatch, chunk_points
):
    monkeypatch.setattr(measurement_channels, "CHUNK_POINTS", chunk_points)
    times = [-1.5, -0.0, 0.0, 2.0]
    values = [-2.5, -0.0, float("nan"), 4.25]
    export_run.channel(times, values, code="=metric,one", unit='+g/"L"')

    _, archive = export_run.bundle({"timeseries"})
    actual = archive.read("timeseries.csv").decode()

    expected = io.StringIO(newline="")
    writer = SafeCsvWriter(expected)
    writer.writerow(run_export_timeseries.TIMESERIES_HEADER)
    for row_index, (time_hours, value) in enumerate(zip(times, values, strict=True)):
        writer.writerow(
            ("s1", "=metric,one", '+g/"L"', time_hours, value, "good", row_index, None, None)
        )
    assert actual == expected.getvalue()


@pytest.mark.parametrize("value", [float("-inf"), -1.5, -0.0, float("nan"), float("inf")])
def test_a_formatted_number_matches_the_safe_csv_writer(value):
    expected = io.StringIO(newline="")
    SafeCsvWriter(expected).writerow([value])

    assert f"{run_export_timeseries._format_float(value)}\r\n" == expected.getvalue()


@pytest.mark.integration
def test_compressible_timeseries_still_counts_against_uncompressed_budget(export_run, monkeypatch):
    export_run.channel(range(1000))
    monkeypatch.setattr(run_export, "BUNDLE_MAX_BYTES", 32_768)

    with pytest.raises(run_export.BundleTooLarge):
        export_run.bundle({"timeseries"})


@pytest.mark.integration
def test_a_reading_is_small_enough_for_two_hundred_thousand_to_fit_the_budget(export_run):
    readings = 10_000
    channels_count = 10
    per_channel = readings // channels_count
    times = (np.arange(per_channel, dtype=np.float64) * 0.01).tolist()
    values = np.linspace(0.1, 99.9, per_channel, dtype=np.float64).tolist()
    export_run.channel(times, values, code="metric_00")
    with _count_statements(export_run.db.get_bind()) as one_metric:
        export_run.bundle({"timeseries"})

    for index in range(1, channels_count):
        export_run.channel(times, values, code=f"metric_{index:02d}")

    with _count_statements(export_run.db.get_bind()) as ten_metrics:
        chunks, archive = export_run.bundle({"timeseries"})
    assert len(ten_metrics) == len(one_metric)
    ts_info = archive.getinfo("timeseries.csv")

    assert ts_info.file_size / readings < 80
    assert ts_info.file_size / readings * 200_000 < run_export.BUNDLE_MAX_BYTES
    assert sum(len(chunk) for chunk in chunks) < ts_info.file_size / 3
    assert len(_rows(archive, "series.csv")) == channels_count
