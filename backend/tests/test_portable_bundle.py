"""Tests for the portable v4 run bundle reader."""

import json
import re
import runpy
import zipfile
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import numpy as np
import pytest

from app.models.domain import Sample
from app.portable.fermplot import bundle
from tests.run_export_fixtures import NOW, FakeExportDB, _bundle, _channel, export_run
from tests.run_export_fixtures import stub_run_export_catalog as stub_run_export_catalog


def _write_archive(tmp_path, chunks, name="run.zip"):
    path = tmp_path / name
    path.write_bytes(b"".join(chunks))
    return path


def _rewrite_zip(source_path, target_path, transforms):
    with zipfile.ZipFile(source_path) as src, zipfile.ZipFile(target_path, "w") as dst:
        for item in src.infolist():
            if item.filename in transforms:
                replacement = transforms[item.filename]
                if replacement is not None:
                    dst.writestr(item.filename, replacement)
            else:
                dst.writestr(item.filename, src.read(item.filename))
    return target_path


def test_readings_joins_series_metadata_without_per_row_json_loads(
    tmp_path, principal_factory, monkeypatch
):
    run = export_run(ph_calibration_buffers=[Decimal("4.01"), Decimal("10.01")])
    ph = _channel([0.0, 1.0], [11.2, 7.0], code="ph", display="pH Probe")
    ph.unit = "pH"
    ph.unavailable = np.array([False, False], dtype=np.bool_)
    od = _channel([0.0], [0.5], code="od600", display="OD 600", reason="reported_unit_missing")
    db = FakeExportDB(
        channels=[od, ph],
        metric_versions=[("od600", 1), ("ph", 1)],
    )
    chunks, _ = _bundle(principal_factory, db, run, {"timeseries"})
    path = _write_archive(tmp_path, chunks)

    real_loads = json.loads
    loads_calls = 0

    def counting_loads(*args, **kwargs):
        nonlocal loads_calls
        loads_calls += 1
        return real_loads(*args, **kwargs)

    monkeypatch.setattr(bundle.json, "loads", counting_loads)
    rows = list(bundle.readings(path, "timeseries"))

    assert loads_calls == 1
    assert len(rows) == 3
    assert [(r["series_key"], r["variable_code"], r["time_hours"], r["value"]) for r in rows] == [
        ("s1", "od600", "0.0", ""),
        ("s2", "ph", "0.0", "11.2"),
        ("s2", "ph", "1.0", "7.0"),
    ]
    assert rows[0]["ineligibility_reason"] == "reported_unit_missing"
    assert rows[0]["advisory"] == ""
    assert rows[1]["advisory"] == "check reading notes"
    assert rows[2]["advisory"] == ""
    assert rows[0]["acquisition_id"] == str(od.channel.acquisition_id)
    assert rows[1]["series_id"] == rows[2]["series_id"]
    assert rows[1]["series_id"].startswith("acquisition-v1:")
    assert [r["source_row_index"] for r in rows] == ["0", "0", "1"]
    assert rows[0]["run_id"] == str(run.id)

    loads_calls = 0
    series_table = bundle.series(path)
    assert loads_calls == 3  # manifest.json + 2 distinct series_descriptor payloads
    assert set(series_table) == {"s1", "s2"}
    assert series_table["s1"]["variable_display_name"] == "OD 600"
    assert series_table["s2"]["variable_display_name"] == "pH Probe"
    assert series_table["s2"]["data_source_id"] == str(ph.channel.data_source_id)
    assert series_table["s2"]["column_name"] == "ph"
    assert series_table["s2"]["series_descriptor"]["unit_symbol"] == "pH"


def test_readings_reads_assays_from_v4_bundle(tmp_path, principal_factory):
    run = export_run()
    db = FakeExportDB(
        assays=[
            (
                SimpleNamespace(
                    id=uuid4(),
                    acquisition_id=None,
                    observation_origin=None,
                    canonical_value_numeric=4.2,
                    value_numeric=4.2,
                    censoring="left",
                    value_text=None,
                    quality="good",
                    method="HPLC",
                    dilution_factor=1.0,
                ),
                Sample(
                    sample_code="S-001",
                    sample_time_hours=12.0,
                    sample_ts_utc=NOW,
                    volume_ml=10,
                    withdrawal_kind="analytical_sample",
                    kind_origin={"kind": "person", "actor": "Scientist", "at": NOW.isoformat()},
                ),
                SimpleNamespace(code="glucose", name="Glucose"),
                SimpleNamespace(symbol="g/L"),
                SimpleNamespace(symbol="g/L"),
                None,
                None,
            )
        ],
    )
    chunks, _ = _bundle(principal_factory, db, run, {"assays"})
    path = _write_archive(tmp_path, chunks)

    rows = list(bundle.readings(path, "assays"))
    assert len(rows) == 1
    assert rows[0]["metric_code"] == "glucose"
    assert rows[0]["censoring"] == "left"
    assert rows[0]["value"] == "4.2"
    assert rows[0]["run_id"] == str(run.id)


def test_reader_rejects_v3_and_corrupt_series_tables(tmp_path, principal_factory):
    run = export_run()
    db = FakeExportDB(channels=[_channel([0.0])], metric_versions=[("od600", 1)])
    chunks, archive = _bundle(principal_factory, db, run, {"timeseries"})
    v4_path = _write_archive(tmp_path, chunks, "v4.zip")

    manifest = json.loads(archive.read("manifest.json"))
    v3_manifest = {**manifest, "bundle_format_version": 3}
    v3_path = _rewrite_zip(v4_path, tmp_path / "v3.zip", {"manifest.json": json.dumps(v3_manifest)})
    with pytest.raises(ValueError, match="v4 run bundle"):
        list(bundle.readings(v3_path, "timeseries"))
    with pytest.raises(ValueError, match="v4 run bundle"):
        bundle.series(v3_path)

    missing_series = _rewrite_zip(v4_path, tmp_path / "missing.zip", {"series.csv": None})
    with pytest.raises(ValueError, match="missing series.csv"):
        list(bundle.readings(missing_series, "timeseries"))

    series_text = archive.read("series.csv").decode()
    header, row = series_text.splitlines()
    dup_series = _rewrite_zip(
        v4_path, tmp_path / "dup.zip", {"series.csv": f"{header}\r\n{row}\r\n{row}\r\n"}
    )
    with pytest.raises(ValueError, match="Duplicate series_key"):
        list(bundle.readings(dup_series, "timeseries"))

    bad_ts = _rewrite_zip(
        v4_path,
        tmp_path / "bad_key.zip",
        {
            "timeseries.csv": (
                "series_key,variable_code,unit,time_hours,value,quality,"
                "source_row_index,ineligibility_reason,reading_notes\r\n"
                "s99,od600,AU,0.0,1.0,good,0,,\r\n"
            )
        },
    )
    with pytest.raises(ValueError, match="Unknown series_key"):
        list(bundle.readings(bad_ts, "timeseries"))


def test_reader_rejects_missing_component_and_oversized_bundle(tmp_path, principal_factory):
    run = export_run()
    db = FakeExportDB(channels=[_channel([0.0])], metric_versions=[("od600", 1)])
    chunks, _ = _bundle(principal_factory, db, run, {"timeseries", "events"})
    path = _write_archive(tmp_path, chunks)

    with pytest.raises(ValueError, match="Include assays"):
        list(bundle.readings(path, "assays"))

    bad_component: Any = "events"
    with pytest.raises(ValueError, match="Select 'timeseries' or 'assays'"):
        list(bundle.readings(path, bad_component))

    big_path = tmp_path / "oversized.zip"
    with zipfile.ZipFile(big_path, "w", compression=zipfile.ZIP_DEFLATED) as dst:
        dst.writestr("big.bin", b"0" * (64 * 1024 * 1024 + 1))
    with pytest.raises(ValueError, match="exceeds 64 MiB"):
        list(bundle.readings(big_path, "timeseries"))


def test_pandas_guide_reads_v4_bundle_and_empty_bundle(tmp_path, principal_factory, monkeypatch):
    guide = Path(__file__).resolve().parents[2] / "docs" / "run-bundle-pandas.md"
    blocks = re.findall(r"```python\n(.*?)```", guide.read_text(), flags=re.DOTALL)
    script = tmp_path / "guide.py"
    script.write_text("\n".join(blocks))
    monkeypatch.chdir(tmp_path)

    glucose = _channel([0.0, 1.0], [1.5, 2.5], code="glucose", display="Glucose (g/L)")
    glucose.channel.column_name = "Glucose (g/L)"
    glucose.unit = "g/L"
    zero_padded = _channel([0.0], [3.0], code="od600", display="OD 01")
    zero_padded.channel.column_name = "01"
    zero_padded.channel.data_source_id = glucose.channel.data_source_id
    unpadded = _channel([0.0], [4.0], code="od600", display="OD 1")
    unpadded.channel.column_name = "1"
    unpadded.channel.data_source_id = glucose.channel.data_source_id
    na_col = _channel([0.0], [5.0], code="od600", display="NA Sensor")
    na_col.channel.column_name = "NA"
    na_col.channel.data_source_id = glucose.channel.data_source_id
    db = FakeExportDB(
        channels=[glucose, zero_padded, unpadded, na_col],
        metric_versions=[("glucose", 1), ("od600", 1)],
        assays=[],
        data_source_uploads=[],
    )
    chunks, _ = _bundle(principal_factory, db, export_run(), {"timeseries", "assays", "sources"})
    (tmp_path / "fed-batch-7-1a2b3c4d.zip").write_bytes(b"".join(chunks))
    result = runpy.run_path(str(script))
    source_id = str(glucose.channel.data_source_id)
    frame = result["frames"][(f"omitted/{source_id}", "Glucose (g/L)")]
    assert frame["value"].tolist() == [1.5, 2.5]
    assert frame.attrs["unit"] == "g/L"
    assert result["frames"][(f"omitted/{source_id}", "01")]["value"].tolist() == [3.0]
    assert result["frames"][(f"omitted/{source_id}", "1")]["value"].tolist() == [4.0]
    assert result["frames"][(f"omitted/{source_id}", "NA")]["value"].tolist() == [5.0]
    assert result["bundle"].fp is None

    empty_db = FakeExportDB(channels=[], metric_versions=[], assays=[], data_source_uploads=[])
    empty_chunks, _ = _bundle(
        principal_factory, empty_db, export_run(), {"timeseries", "assays", "sources"}
    )
    (tmp_path / "fed-batch-7-1a2b3c4d.zip").write_bytes(b"".join(empty_chunks))
    empty_result = runpy.run_path(str(script))
    assert empty_result["points"].empty
    assert empty_result["frames"] == {}
    assert empty_result["bundle"].fp is None
