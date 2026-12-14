"""Time-series CSV fields and member limits in streamed run exports."""

import csv
import io
import json

import pytest

from app.services import run_export
from tests.run_export_fixtures import FakeExportDB, _bundle, _channel, export_run
from tests.run_export_fixtures import stub_run_export_catalog as stub_run_export_catalog


def test_embedded_delimiters_and_line_breaks_survive_interleaved_channels(principal_factory):
    first = _channel([0, 2], [-1, 3], display='=A,"µ"\r\nB')
    first.channel.column_name = 'value,"one"'
    second = _channel([1], display="Second", reason="unit_evidence_unreviewed")
    db = FakeExportDB(channels=[first, second], metric_versions=[("od600", 1)])

    _, archive = _bundle(principal_factory, db, export_run(), {"timeseries"})
    stream = io.StringIO(archive.read("timeseries.csv").decode(), newline="")
    rows = list(csv.DictReader(stream))

    assert [row["variable_display_name"] for row in rows] == [
        '\'=A,"µ"\r\nB',
        "Second",
        '\'=A,"µ"\r\nB',
    ]
    assert [row["value"] for row in rows] == ["-1.0", "", "3.0"]
    assert rows[1]["ineligibility_reason"] == "unit_evidence_unreviewed"
    origin = json.loads(rows[2]["observation_origin"])
    assert (origin["column_name"], origin["row_index"]) == ('value,"one"', 1)


def test_compressible_timeseries_still_counts_against_uncompressed_budget(
    principal_factory, monkeypatch
):
    db = FakeExportDB(channels=[_channel(range(100))], metric_versions=[("od600", 1)])
    monkeypatch.setattr(run_export, "BUNDLE_MAX_BYTES", 32_768)

    with pytest.raises(run_export.BundleTooLarge):
        _bundle(principal_factory, db, export_run(), {"timeseries"})
