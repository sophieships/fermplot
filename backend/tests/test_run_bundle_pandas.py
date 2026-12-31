"""The pandas guide in docs/run-bundle-pandas.md reads a bundle the export route built."""

import hashlib
import io
import re
import runpy
import zipfile
from pathlib import Path

import pandas as pd
import pytest

from tests.layout_profile_fixtures import HOURS, document, value
from tests.planning_fixtures import planning as planning
from tests.source_file_split_fixtures import _drain
from tests.source_file_split_fixtures import splitting as splitting
from tests.test_unavailable_observations import _ingest
from tests.unit_resolution_support import create_run, ingest, keyed, prepare_catalog
from tests.unit_resolution_support import ingest_auth as ingest_auth
from tests.upload_fixtures import _approved_revision, _stage
from tests.workbook_fixtures import Sheet, workbook

GUIDE = Path(__file__).resolve().parents[2] / "docs" / "run-bundle-pandas.md"
BUNDLE_NAME = "fed-batch-7-1a2b3c4d.zip"
SOURCE = "Time (h),Glucose (g/L),OD 600\n0,1.5,0.1\n1,2.5,0.2\n2,3.5,0.4\n"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
HEADER = ["Time (h)", "Glucose (g/L)"]


def _run_guide(directory: Path, bundle: bytes) -> dict:
    blocks = re.findall(r"```python\n(.*?)```", GUIDE.read_text(), flags=re.DOTALL)
    script = directory / "guide.py"
    script.write_text("\n".join(blocks))
    (directory / BUNDLE_NAME).write_bytes(bundle)
    return runpy.run_path(str(script))


def _with_changed_byte(bundle: bytes, member: str) -> bytes:
    changed = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(bundle)) as source, zipfile.ZipFile(changed, "w") as copy:
        for name in source.namelist():
            content = source.read(name)
            if name == member:
                content = content[:-2] + bytes([content[-2] ^ 1]) + content[-1:]
            copy.writestr(name, content)
    return changed.getvalue()


@pytest.mark.integration
def test_guide_reads_each_channel_with_its_unit_and_source_digest(
    client, monkeypatch, tmp_path, ingest_auth
):
    accepted = _ingest(client, ingest_auth, SOURCE)
    exported = client.get(
        f"/api/runs/{accepted['run_id']}/export", headers={"Authorization": ingest_auth}
    )
    assert exported.status_code == 200, exported.text
    monkeypatch.chdir(tmp_path)

    guide = _run_guide(tmp_path, exported.content)

    digest = hashlib.sha256(SOURCE.encode()).hexdigest()
    frames = guide["frames"]
    assert set(frames) == {
        ("sources/unavailable.csv", "Glucose (g/L)"),
        ("sources/unavailable.csv", "OD 600"),
    }
    glucose = frames[("sources/unavailable.csv", "Glucose (g/L)")]
    assert glucose.index.tolist() == [0.0, 1.0, 2.0]
    assert glucose["value"].tolist() == [1.5, 2.5, 3.5]
    assert glucose.attrs["unit"] == "g/L"
    assert glucose.attrs["source_sha256"] == digest
    od = frames[("sources/unavailable.csv", "OD 600")]
    assert od["value"].tolist() == [0.1, 0.2, 0.4]
    assert od["ineligibility_reason"].tolist() == ["reported_unit_missing"] * 3
    assert pd.isna(od.attrs["unit"])
    assert od.attrs["source_sha256"] == digest
    assert guide["manifest"]["data_revision"] == glucose.attrs["data_revision"]

    with pytest.raises(ValueError, match="does not match its recorded SHA-256"):
        _run_guide(tmp_path, _with_changed_byte(exported.content, "sources/unavailable.csv"))
    assert glucose.attrs["source_sheet"] is None
    assert glucose.attrs["source_profile"] is None


def _sheet(first: float) -> Sheet:
    return Sheet([HEADER, [0, first], [1, first + 1]])


def _staged_workbook(client, sheets: dict[str, Sheet]) -> str:
    response = _stage(client, {}, content=workbook(sheets), filename="plate.xlsx", media=XLSX)
    assert response.status_code == 201, response.text
    return response.json()["result"]["id"]


def _read_under_profile(client, engine, sheet: str, staged_id: str) -> tuple[str, str, str]:
    layout = document(HEADER, [HOURS, value()])
    layout["container"] = {"kind": "workbook", "sheet": sheet, "header_rows": 1}
    example = _staged_workbook(client, {sheet: _sheet(0)})
    profile_id, revision_id = _approved_revision(client, {}, example, layout, name=sheet)
    planned = client.post(
        "/api/source-file-batches",
        headers=keyed({}),
        json={
            "source_profile_revision_id": revision_id,
            "rows": [{"source_file_id": staged_id, "new_run_name": "Plate", "timezone": "UTC"}],
            "experiment_etags": {},
        },
    )
    assert planned.status_code == 201, planned.text
    batch_id = planned.json()["result"]["id"]
    ingesting = client.post(f"/api/source-file-batches/{batch_id}/ingest")
    assert ingesting.status_code == 200, ingesting.text
    _drain(engine, 1)
    outcome = client.get(f"/api/source-file-batches/{batch_id}").json()
    return outcome["files"][0]["run"]["id"], profile_id, revision_id


@pytest.mark.integration
def test_guide_names_the_sheet_and_profile_revision_a_workbook_source_was_read_under(
    splitting, monkeypatch, tmp_path
):
    client, engine = splitting
    staged = _staged_workbook(client, {"Data": _sheet(5), "Reference": _sheet(30)})
    run_id, profile_id, revision_id = _read_under_profile(client, engine, "Reference", staged)
    exported = client.get(f"/api/runs/{run_id}/export")
    assert exported.status_code == 200, exported.text
    monkeypatch.chdir(tmp_path)

    guide = _run_guide(tmp_path, exported.content)

    glucose = guide["frames"][("sources/plate.xlsx", "Glucose (g/L)")]
    assert glucose.attrs["source_sheet"] == "Reference"
    assert glucose.attrs["source_profile"] == {
        "id": profile_id,
        "name": "Reference",
        "revision": {"id": revision_id, "revision_number": 1},
    }


@pytest.mark.integration
def test_guide_keeps_readings_when_two_source_files_are_missing(
    client, monkeypatch, tmp_path, ingest_auth
):
    prepare_catalog()
    run_id = create_run("Two instruments")

    def upload(name, rows):
        job = ingest(client, ingest_auth, name, "Time (h),Glucose (g/L)\n" + rows, run_id)
        assert job["status"] == "completed", job
        return job["data_source_id"]

    first = upload("first.csv", "0,10\n1,11\n")
    second = upload("second.csv", "2,12\n3,13\n")
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path / "unavailable"))
    exported = client.get(f"/api/runs/{run_id}/export", headers={"Authorization": ingest_auth})
    assert exported.status_code == 200, exported.text
    monkeypatch.chdir(tmp_path)

    frames = _run_guide(tmp_path, exported.content)["frames"]
    assert {
        key: (frame.attrs["data_source_id"], frame.attrs["source_file"], frame["value"].to_dict())
        for key, frame in frames.items()
    } == {
        (f"omitted/{first}", "Glucose (g/L)"): (first, "first.csv", {0: 10, 1: 11}),
        (f"omitted/{second}", "Glucose (g/L)"): (second, "second.csv", {2: 12, 3: 13}),
    }


@pytest.mark.integration
def test_guide_returns_no_frames_before_first_upload(client, monkeypatch, tmp_path, ingest_auth):
    run_id = create_run("No uploads")
    exported = client.get(f"/api/runs/{run_id}/export", headers={"Authorization": ingest_auth})
    assert exported.status_code == 200, exported.text
    monkeypatch.chdir(tmp_path)
    guide = _run_guide(tmp_path, exported.content)
    assert guide["points"].empty
    assert guide["frames"] == {}
    assert guide["bundle"].fp is None
