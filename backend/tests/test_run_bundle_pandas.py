"""The pandas guide in docs/run-bundle-pandas.md reads a bundle the export route built."""

import hashlib
import io
import re
import runpy
import zipfile
from pathlib import Path

import pandas as pd
import pytest

from tests.test_unavailable_observations import API_KEY, _ingest

GUIDE = Path(__file__).resolve().parents[2] / "docs" / "run-bundle-pandas.md"
BUNDLE_NAME = "fed-batch-7-1a2b3c4d.zip"
SOURCE = "Time (h),Glucose (g/L),OD 600\n0,1.5,0.1\n1,2.5,0.2\n2,3.5,0.4\n"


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
def test_guide_reads_each_channel_with_its_unit_and_source_digest(client, monkeypatch, tmp_path):
    accepted = _ingest(client, monkeypatch, SOURCE)
    exported = client.get(f"/api/runs/{accepted['run_id']}/export", headers={"X-Api-Key": API_KEY})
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
    assert od["value"].isna().all()
    assert od["ineligibility_reason"].tolist() == ["reported_unit_missing"] * 3
    assert pd.isna(od.attrs["unit"])
    assert od.attrs["source_sha256"] == digest
    assert guide["manifest"]["data_revision"] == glucose.attrs["data_revision"]

    with pytest.raises(ValueError, match="does not match its recorded SHA-256"):
        _run_guide(tmp_path, _with_changed_byte(exported.content, "sources/unavailable.csv"))
