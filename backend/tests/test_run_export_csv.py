"""Time-series CSV fields, series normalization, and member limits in streamed run exports."""

import csv
import io
import json
from uuid import uuid4

import numpy as np
import pytest

from app.services import run_export, run_export_timeseries
from app.services.csv_safety import SafeCsvWriter
from tests.run_export_fixtures import FakeExportDB, _bundle, _channel, export_run
from tests.run_export_fixtures import stub_run_export_catalog as stub_run_export_catalog


def test_embedded_delimiters_and_line_breaks_survive_interleaved_channels(principal_factory):
    first = _channel([0, 2], [-1, 3], display='=A,"µ"\r\nB')
    first.channel.column_name = 'value,"one"'
    second = _channel([1], display="Second", reason="unit_evidence_unreviewed")
    db = FakeExportDB(channels=[first, second], metric_versions=[("od600", 1)])

    _, archive = _bundle(principal_factory, db, export_run(), {"timeseries"})
    series = {
        row["series_key"]: row
        for row in csv.DictReader(io.StringIO(archive.read("series.csv").decode(), newline=""))
    }
    rows = list(csv.DictReader(io.StringIO(archive.read("timeseries.csv").decode(), newline="")))

    assert [series[row["series_key"]]["variable_display_name"] for row in rows] == [
        '\'=A,"µ"\r\nB',
        "Second",
        '\'=A,"µ"\r\nB',
    ]
    assert [row["value"] for row in rows] == ["-1.0", "", "3.0"]
    assert rows[1]["ineligibility_reason"] == "unit_evidence_unreviewed"
    assert (series[rows[2]["series_key"]]["column_name"], rows[2]["source_row_index"]) == (
        'value,"one"',
        "1",
    )


def test_multi_segment_series_key_deduplicates_chunks_and_splits_distinct_segments(
    principal_factory,
):
    chunk_a = _channel([0.0, 1.0], [1.0, 2.0], display="OD Probe A")
    chunk_b = _channel([2.0, 3.0], [3.0, 4.0], display="OD Probe A")
    chunk_b.row_index = np.array([2, 3], dtype=np.int64)
    different_display = _channel([4.0], [5.0], display="OD Probe B")
    different_source = _channel([5.0], [6.0], display="OD Probe A")
    different_source.channel.data_source_id = uuid4()
    different_column = _channel([6.0], [7.0], display="OD Probe A")
    different_column.channel.column_name = "od600_alt"
    db = FakeExportDB(
        channels=[chunk_a, chunk_b, different_display, different_source, different_column],
        metric_versions=[("od600", 1)],
    )

    _, archive = _bundle(principal_factory, db, export_run(), {"timeseries"})
    series_rows = list(csv.DictReader(io.StringIO(archive.read("series.csv").decode(), newline="")))
    ts_rows = list(csv.DictReader(io.StringIO(archive.read("timeseries.csv").decode(), newline="")))

    assert [row["series_key"] for row in series_rows] == ["s1", "s2", "s3", "s4"]
    assert [row["series_key"] for row in ts_rows] == ["s1", "s1", "s1", "s1", "s2", "s3", "s4"]
    by_key = {row["series_key"]: row for row in series_rows}
    assert by_key["s1"]["variable_display_name"] == "OD Probe A"
    assert by_key["s2"]["variable_display_name"] == "OD Probe B"
    assert by_key["s3"]["data_source_id"] == str(different_source.channel.data_source_id)
    assert by_key["s4"]["column_name"] == "od600_alt"
    assert len({row["series_id"] for row in series_rows}) == 1
    assert json.loads(by_key["s1"]["series_descriptor"])["unit_symbol"] == "AU"


@pytest.mark.parametrize("split_channels", [False, True])
def test_timeseries_fast_path_matches_safe_csv_writer_byte_for_byte(
    principal_factory, split_channels
):
    times = [-float("inf"), -1.5, -0.0, 0.0, float("inf")]
    values = [float("-inf"), -2.5, -0.0, float("nan"), 4.25]
    if split_channels:
        first = _channel(times[:2], values[:2], code="=metric,one")
        second = _channel(times[2:], values[2:], code="=metric,one")
        second.channel.acquisition_id = first.channel.acquisition_id
        second.channel.data_source_id = first.channel.data_source_id
        second.channel.column_name = first.channel.column_name
        second.row_index = np.array([2, 3, 4], dtype=np.int32)
        channels = [first, second]
    else:
        channels = [_channel(times, values, code="=metric,one")]
    for ch in channels:
        ch.unit = '+g/"L"'
    db = FakeExportDB(channels=channels, metric_versions=[("=metric,one", 1)])

    _, archive = _bundle(principal_factory, db, export_run(), {"timeseries"})
    actual = archive.read("timeseries.csv").decode()

    expected = io.StringIO(newline="")
    writer = SafeCsvWriter(expected)
    writer.writerow(run_export_timeseries.TIMESERIES_HEADER)
    for row_index, (time_hours, value) in enumerate(zip(times, values, strict=True)):
        writer.writerow(
            ("s1", "=metric,one", '+g/"L"', time_hours, value, "good", row_index, None, None)
        )
    assert actual == expected.getvalue()


def test_compressible_timeseries_still_counts_against_uncompressed_budget(
    principal_factory, monkeypatch
):
    db = FakeExportDB(channels=[_channel(range(1000))], metric_versions=[("od600", 1)])
    monkeypatch.setattr(run_export, "BUNDLE_MAX_BYTES", 32_768)

    with pytest.raises(run_export.BundleTooLarge):
        _bundle(principal_factory, db, export_run(), {"timeseries"})


def test_two_hundred_thousand_readings_stay_lean_and_within_budget(principal_factory, monkeypatch):
    monkeypatch.setattr(run_export, "BUNDLE_PREPARATION_SECONDS", 3600)
    readings = 200_000
    channels_count = 10
    per_channel = readings // channels_count
    times = np.arange(per_channel, dtype=np.float64) * 0.01
    values = np.linspace(0.1, 99.9, per_channel, dtype=np.float64)
    codes = [f"metric_{index:02d}" for index in range(channels_count)]
    db = FakeExportDB(
        channels=[_channel(times, values, code=code) for code in codes],
        metric_versions=[(code, 1) for code in codes],
    )

    chunks, archive = _bundle(principal_factory, db, export_run(), {"timeseries"})
    ts_info = archive.getinfo("timeseries.csv")
    uncompressed_total = sum(info.file_size for info in archive.infolist())
    bytes_per_reading = ts_info.file_size / readings

    assert bytes_per_reading < 80
    assert uncompressed_total < run_export.BUNDLE_MAX_BYTES
    assert sum(len(chunk) for chunk in chunks) < ts_info.file_size
    assert len(archive.read("series.csv").decode().splitlines()) == channels_count + 1
