"""Excel download requests for run lists and comparison tables."""

from io import BytesIO
from uuid import uuid4

import pytest
from openpyxl import load_workbook
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import AuditAction, AuditLog, TargetType
from tests.artifact_fixtures import series_study as series_study
from tests.unit_resolution_support import INGEST_WORKSPACE_ID, create_run
from tests.unit_resolution_support import ingest_auth as ingest_auth

pytestmark = pytest.mark.integration


def test_workbook_selection_requires_every_run(client, ingest_auth):
    ids = [create_run("+One"), create_run("-Two")]
    headers = {"Authorization": ingest_auth}
    url = "/api/runs/export.xlsx"
    assert client.post(url, json=[*ids, str(uuid4())], headers=headers).status_code == 404
    comparison = {"series_representation": "acquisition-v2", "run_ids": ids}
    meeting = {"headers": ["Run"], "run_ids": ids, "rows": [["+One"], ["-Two"]]}
    for selection in [ids, comparison, {"comparison": comparison, "meeting": meeting}]:
        response = client.post(
            url, params={"omit_scale": ["tip_speed", "vvm"]}, json=selection, headers=headers
        )
        assert response.status_code == 200, response.text
        book = load_workbook(BytesIO(response.content))
        assert [row[0] for row in list(book["Summary"].values)[1:]] == ["+One", "-Two"]
    with SessionLocal() as db:
        records = db.scalars(
            select(AuditLog).where(
                AuditLog.workspace_id == INGEST_WORKSPACE_ID,
                AuditLog.action == AuditAction.EXPORT,
                AuditLog.target_type == TargetType.WORKSPACE,
            )
        )
        assert sorted(
            row.after_json["filename"]
            for row in records
            if row.after_json is not None
            and row.after_json.get("run_ids") == ids
            and row.after_json.get("omit_scale") == ["tip_speed", "vvm"]
        ) == ["fermplot-comparison.xlsx", "fermplot-comparison.xlsx", "fermplot-runs.xlsx"]


def test_displayed_table_retains_typed_numbers_and_literal_sources(series_study):
    ids = list(map(str, series_study.run_ids))
    source = "Calculated · Probe · 4 readings · 1 skipped · Np 5 · " + "R" * 500
    request = {
        "comparison": {"series_representation": "acquisition-v2", "run_ids": ids},
        "meeting": {
            "headers": ["Run", "Peak", "Source"],
            "run_ids": ids[::-1],
            "rows": [["=label", 3.346, source] for _ in ids],
        },
    }
    path = "/api/runs/export.xlsx"
    response = series_study.client.post(path, json=request)
    assert response.status_code == 200, response.text
    book = load_workbook(BytesIO(response.content))
    sheet = book["Meeting table"]
    assert sheet["A2"].data_type == "s"
    assert list(sheet.values)[1] == ("=label", 3.346, source, ids[-1])
    request["meeting"]["rows"].pop()
    assert series_study.client.post(path, json=request).status_code == 422
