"""Tests for the portable run bundle reader."""

import json
import re
import runpy
import zipfile
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.portable.fermplot import bundle
from tests.run_export_fixtures import NOW
from tests.run_export_fixtures import export_run as export_run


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


@pytest.mark.integration
def test_readings_joins_series_metadata_without_per_row_json_loads(
    tmp_path, export_run, monkeypatch
):
    export_run.run.ph_calibration_buffers = [Decimal("4.01"), Decimal("10.01")]
    od = export_run.channel([0.0], [0.5], display="OD 600", reason="reported_unit_missing")
    ph = export_run.channel([0.0, 1.0], [11.2, 7.0], code="ph", unit="pH", display="pH Probe")
    chunks, _ = export_run.bundle({"timeseries"})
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
        ("s1", "od_600", "0.0", "0.5"),
        ("s2", "ph", "0.0", "11.2"),
        ("s2", "ph", "1.0", "7.0"),
    ]
    assert rows[0]["ineligibility_reason"] == "reported_unit_missing"
    assert rows[0]["advisory"] == ""
    assert rows[1]["advisory"] == "check reading notes"
    assert rows[2]["advisory"] == ""
    assert rows[0]["acquisition_id"] == str(od.acquisition_id)
    assert rows[1]["series_id"] == rows[2]["series_id"]
    assert rows[1]["series_id"].startswith("acquisition-v1:")
    assert [r["source_row_index"] for r in rows] == ["0", "0", "1"]
    assert rows[0]["run_id"] == str(export_run.run.id)

    loads_calls = 0
    series_table = bundle.series(path)
    assert loads_calls == 3  # manifest.json + 2 distinct series_descriptor payloads
    assert set(series_table) == {"s1", "s2"}
    assert series_table["s1"]["variable_display_name"] == "OD 600"
    assert series_table["s2"]["variable_display_name"] == "pH Probe"
    assert series_table["s2"]["data_source_id"] == str(ph.data_source_id)
    assert series_table["s2"]["column_name"] == "ph"
    assert series_table["s2"]["series_descriptor"]["unit_symbol"] == "pH"


@pytest.mark.core
@pytest.mark.integration
def test_readings_reads_assays_from_v4_and_v5_bundles(tmp_path, export_run):
    sample = export_run.sample(sample_time_hours=12.0, sample_ts_utc=NOW, volume_ml=10)
    export_run.assay(sample, value_numeric=4.2, method="HPLC", aliquot="A")
    export_run.assay(sample, value_numeric=0.1, method="HPLC", aliquot="B", censoring="left")
    chunks, archive = export_run.bundle({"assays"})
    v5_path = _write_archive(tmp_path, chunks)
    v4_manifest = {**json.loads(archive.read("manifest.json")), "bundle_format_version": 4}
    v4_assays = re.sub(r",[^,]*(?=\r\n)", "", archive.read("assays.csv").decode())
    v4_path = _rewrite_zip(
        v5_path,
        tmp_path / "v4.zip",
        {"manifest.json": json.dumps(v4_manifest), "assays.csv": v4_assays},
    )

    rows, v4_rows = (
        sorted(bundle.readings(path, "assays"), key=lambda row: row["censoring"])
        for path in (v5_path, v4_path)
    )

    assert v4_rows == rows
    assert [(row["metric_code"], row["value"], row["censoring"]) for row in rows] == [
        ("glucose", "4.2", ""),
        ("glucose", "", "left"),
    ]
    assert [row["ineligibility_reason"] for row in rows] == ["", "result_censored"]
    assert {row["run_id"] for row in rows} == {str(export_run.run.id)}


@pytest.mark.integration
def test_readings_pass_an_assay_value_over_the_default_csv_field_limit(tmp_path, export_run):
    trace = [index / 7 for index in range(10_000)]
    export_run.assay(export_run.sample(), resolved=False, value_json=trace)
    chunks, _ = export_run.bundle({"assays"})

    (row,) = bundle.readings(_write_archive(tmp_path, chunks), "assays")

    assert (row["metric_code"], row["value"]) == ("glucose", "")


@pytest.mark.integration
def test_reader_rejects_v3_and_corrupt_series_tables(tmp_path, export_run):
    export_run.channel([0.0])
    chunks, archive = export_run.bundle({"timeseries"})
    v5_path = _write_archive(tmp_path, chunks, "v5.zip")

    manifest = json.loads(archive.read("manifest.json"))
    v3_manifest = {**manifest, "bundle_format_version": 3}
    v3_path = _rewrite_zip(v5_path, tmp_path / "v3.zip", {"manifest.json": json.dumps(v3_manifest)})
    with pytest.raises(ValueError, match="v4 or v5 run bundle"):
        list(bundle.readings(v3_path, "timeseries"))
    with pytest.raises(ValueError, match="v4 or v5 run bundle"):
        bundle.series(v3_path)

    missing_series = _rewrite_zip(v5_path, tmp_path / "missing.zip", {"series.csv": None})
    with pytest.raises(ValueError, match="missing series.csv"):
        list(bundle.readings(missing_series, "timeseries"))

    series_text = archive.read("series.csv").decode()
    header, row = series_text.splitlines()
    dup_series = _rewrite_zip(
        v5_path, tmp_path / "dup.zip", {"series.csv": f"{header}\r\n{row}\r\n{row}\r\n"}
    )
    with pytest.raises(ValueError, match="Duplicate series_key"):
        list(bundle.readings(dup_series, "timeseries"))

    bad_ts = _rewrite_zip(
        v5_path,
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


@pytest.mark.integration
def test_reader_rejects_missing_component_and_oversized_bundle(tmp_path, export_run):
    export_run.channel([0.0])
    chunks, _ = export_run.bundle({"timeseries", "events"})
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


@pytest.mark.integration
def test_pandas_guide_reads_bundle_and_empty_bundle(tmp_path, export_run, monkeypatch):
    guide = Path(__file__).resolve().parents[2] / "docs" / "run-bundle-pandas.md"
    blocks = re.findall(r"```python\n(.*?)```", guide.read_text(), flags=re.DOTALL)
    script = tmp_path / "guide.py"
    script.write_text("\n".join(blocks))
    monkeypatch.chdir(tmp_path)

    components = {"timeseries", "assays", "sources"}
    empty_chunks, _ = export_run.bundle(components)
    source = export_run.source()
    export_run.channel(
        [0.0, 1.0],
        [1.5, 2.5],
        code="glucose",
        unit="g/L",
        display="Glucose (g/L)",
        column="Glucose (g/L)",
        source=source,
    )
    for column, value in (("01", 3.0), ("1", 4.0), ("NA", 5.0)):
        export_run.channel([0.0], [value], display=f"OD {column}", column=column, source=source)
    chunks, _ = export_run.bundle(components)
    (tmp_path / "fed-batch-7-1a2b3c4d.zip").write_bytes(b"".join(chunks))
    result = runpy.run_path(str(script))
    source_id = str(source.id)
    frame = result["frames"][(f"omitted/{source_id}", "Glucose (g/L)")]
    assert frame["value"].tolist() == [1.5, 2.5]
    assert frame.attrs["unit"] == "g/L"
    assert result["frames"][(f"omitted/{source_id}", "01")]["value"].tolist() == [3.0]
    assert result["frames"][(f"omitted/{source_id}", "1")]["value"].tolist() == [4.0]
    assert result["frames"][(f"omitted/{source_id}", "NA")]["value"].tolist() == [5.0]
    assert result["bundle"].fp is None

    (tmp_path / "fed-batch-7-1a2b3c4d.zip").write_bytes(b"".join(empty_chunks))
    empty_result = runpy.run_path(str(script))
    assert empty_result["points"].empty
    assert empty_result["frames"] == {}
    assert empty_result["bundle"].fp is None
