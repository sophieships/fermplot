"""Load a pinned workbook and read its attributed runs as a demo visitor."""

import io
import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core.digests import sha256_hex
from app.db.corpus import public_example
from app.db.database import SessionLocal
from app.db.ensure_demo_user import ensure_demo_user
from app.db.seeds.runner import seed_metrics
from app.main import app
from app.models.domain import DataSource, MeasurementChannel, Run, UploadedFile, Workspace
from tests.unit_resolution_support import adopt_default_units
from tests.workbook_fixtures import Sheet, workbook

pytestmark = pytest.mark.integration

FIRST = "D-161646 pH 4 (1)"
SECOND = "D-161646 pH 4 (2)"
DEMO_EMAIL = "demo@fermplot.test"


@pytest.fixture
def pinned_example(tmp_path, monkeypatch):
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path / "uploads"))
    manifest = tmp_path / "manifest.jsonl"
    layout = tmp_path / "layout.json"
    reviewed = json.loads(public_example.REVIEWED_LAYOUT.read_text())
    reviewed["sheets"] = {FIRST: [4, ""], SECOND: [4, ""]}
    layout.write_text(json.dumps(reviewed))

    def pin(data: bytes, sha256: str):
        manifest.write_text(
            json.dumps(
                {
                    "file": public_example.PINNED_FILE,
                    "source_url": "https://example.test/workbook.xlsx",
                    "deposit": "Example deposit, version 1",
                    "licence": "CC-BY-4.0",
                    "bytes": len(data),
                    "sha256": sha256,
                }
            )
            + "\n"
        )
        opened = []

        def fetch(url, *, timeout):
            opened.append(url)
            return io.BytesIO(data)

        monkeypatch.setattr(public_example, "urlopen", fetch)
        return manifest, layout, opened

    return pin


def _sheet(first_ph: float, glucose: float) -> Sheet:
    header = (
        "Time|4 - Acid flow rate|4 - Acid volume pumped|4 - Air flow|4 - Base flow rate|"
        "4 - Base volume pumped|4 -  pressure reading|4 - CER|4 - CO2%|4 - DO|"
        "4 - Feed#1 flow rate|4 - Feed#1 volume pumped|4 - Gas flow (Air/mix).SP|4 - O2%|"
        "4 - OUR|4 - pH|4 - RQ|4 - Sampling events|4 - Stir speed|4 - Temperature|"
        "4 - Volume|4 - Volume - sampled||offline data|Time (h)|"
        "Volume (ml, adjusted for evaporation)|Sample volume (ml)|Feed volume (ml)|"
        "Galacturonate (g/L, residual)|Galacturonate consumed (g)|Glucose (g/L)|"
        "Mucic acid (g/L)|CDW (g/L)"
    ).split("|")
    first = [None] * len(header)
    first[0], first[9], first[15], first[19] = 0, 50, first_ph, 30
    first[24], first[30], first[32] = 0.5, glucose, 3
    second = [None] * len(header)
    second[0], second[9], second[15], second[19] = 1, 51, first_ph - 0.01, 31
    return Sheet([header, first, second])


def test_public_example_is_idempotent_and_the_demo_reads_its_citation_and_clock_names(
    guarded_database, jwt_session_mode, pinned_example, monkeypatch
):
    monkeypatch.setenv("DEMO_USER_EMAIL", DEMO_EMAIL)
    monkeypatch.setenv("DEMO_WORKSPACE_SLUG", "demo-lab")
    data = workbook(
        {
            "Description": Sheet([["Workbook notes"]]),
            FIRST: _sheet(4.1, 8.5),
            SECOND: _sheet(4.2, 7.25),
        }
    )
    manifest, layout, opened = pinned_example(data, sha256_hex(data))
    with SessionLocal() as db:
        seed_metrics(db)
        adopt_default_units(
            {"do": "%", "ph": "pH", "temperature": "C", "glucose": "g/L", "dry_cell_weight": "g/L"}
        )
        db.add(Workspace(slug="demo-lab", name="Demo Lab"))
        db.commit()
        demo_id = ensure_demo_user(db, email=DEMO_EMAIL).workspace_id
        workspace_id = public_example.load_public_example(db, manifest=manifest, layout_path=layout)
        assert (
            public_example.load_public_example(db, manifest=manifest, layout_path=layout)
            == workspace_id
        )
        runs = {
            name: run_id
            for name, run_id in db.execute(
                select(Run.name, Run.id).where(Run.workspace_id == workspace_id)
            )
        }
        assert set(runs) == {FIRST, SECOND}
        assert db.scalar(select(func.count(Run.id)).where(Run.workspace_id == workspace_id)) == 2
        assert (
            db.scalar(
                select(func.count(DataSource.id)).where(DataSource.workspace_id == workspace_id)
            )
            == 2
        )
        assert (
            db.scalar(
                select(func.count(UploadedFile.id)).where(UploadedFile.workspace_id == workspace_id)
            )
            == 1
        )
        counts = {
            run_id: count
            for run_id, count in db.execute(
                select(MeasurementChannel.run_id, func.sum(MeasurementChannel.point_count))
                .where(MeasurementChannel.workspace_id == workspace_id)
                .group_by(MeasurementChannel.run_id)
            )
        }
        assert counts == {runs[FIRST]: 8, runs[SECOND]: 8}
    assert opened == ["https://example.test/workbook.xlsx"]

    with TestClient(app, base_url="https://app.example") as client:
        login = client.post("/api/auth/demo")
        assert login.status_code == 200, login.text
        workspaces = {workspace["name"]: workspace for workspace in login.json()["workspaces"]}
        assert workspaces["Demo Lab"]["id"] == str(demo_id)
        example = workspaces["Public example"]
        assert example["id"] == str(workspace_id)
        assert example["role"] == "viewer"
        citation = {
            "authors": [
                "Anu Tamminen",
                "Rosalina Turunen",
                "Dorothee Barth",
                "Virve Vidgren",
                "Marilyn G. Wiebe",
            ],
            "title": "Data for growth of marine Trichoderma sp. T2 in ambr250 to produce mucic acid",
            "year": 2022,
            "publisher": "Zenodo",
            "doi": "10.5281/zenodo.5846028",
            "license": "CC BY 4.0",
        }
        assert example["dataset_citation"] == citation
        headers = {"X-Workspace-ID": str(workspace_id)}
        for run_id, glucose in [(runs[FIRST], 8.5), (runs[SECOND], 7.25)]:
            path = f"/api/runs/{run_id}"
            detail = client.get(path, headers=headers)
            assert detail.status_code == 200, detail.text
            assert detail.json()["dataset_citation"] == citation
            observed = client.get(
                f"{path}/data", headers=headers, params={"series_representation": "acquisition-v2"}
            )
            assert observed.status_code == 200, observed.text
            values = {
                item["variable_name"]: item["values"] for item in observed.json()["variables"]
            }
            assert values["glucose"] == [glucose]
            assert values["temperature"] == [30, 31]
            assert client.patch(path, headers=headers, json={"name": "Edited"}).status_code == 403

        comparison = client.post(
            "/api/runs/compare",
            headers=headers,
            json={
                "series_representation": "acquisition-v2",
                "run_ids": [str(runs[FIRST]), str(runs[SECOND])],
                "metrics": ["ph"],
                "event_anchor_kind": None,
            },
        )
        assert comparison.status_code == 200, comparison.text
        assert [
            (series["run_id"], series["source_display_name"])
            for series in comparison.json()["series"]
        ] == [
            (str(runs[FIRST]), "Tamminen2022_ambr_online_offline_data.xlsx · D-161646 pH 4 (1)"),
            (str(runs[SECOND]), "Tamminen2022_ambr_online_offline_data.xlsx · D-161646 pH 4 (2)"),
        ]


def test_a_digest_mismatch_stops_before_the_workspace_is_created(guarded_database, pinned_example):
    manifest, layout, _ = pinned_example(b"abc", "0" * 64)
    with SessionLocal() as db:
        with pytest.raises(ValueError, match="expected 3 bytes and SHA-256") as refused:
            public_example.load_public_example(db, manifest=manifest, layout_path=layout)
        assert "expected 3 bytes and SHA-256 " + "0" * 64 in str(refused.value)
        assert "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad" in str(
            refused.value
        )
        assert not db.scalar(select(Workspace.id).where(Workspace.slug == "public-example"))
