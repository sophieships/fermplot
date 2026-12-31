import sqlite3
from contextlib import closing
from io import BytesIO
from uuid import uuid4

import pytest
from openpyxl import load_workbook

from app.services.excel import ExcelData
from app.services.excel_selection import collect_excel
from tests.run_export_fixtures import export_run as export_run
from tests.unit_resolution_support import create_run
from tests.unit_resolution_support import ingest_auth as ingest_auth

pytestmark = pytest.mark.integration


def test_run_workbook_preserves_unavailable_and_repeated_readings(export_run):
    export_run.run.name = "=SUM(A1:A2)"
    export_run.channel([0, 1, 1], [3.5, -4, 6])
    export_run.channel([2], [11], code="ph", reason="reported_unit_missing")
    export_run.assay(export_run.sample(sample_time_hours=1, sample_code="@tube"), value_numeric=4.2)
    with closing(sqlite3.connect("")) as spool:
        data = ExcelData(spool, "test")
        collect_excel(data, export_run.db, export_run.actor, [export_run.run.id])
        path = data.save()
        try:
            book = load_workbook(path)
        finally:
            path.unlink()
    assert book["Summary"]["A2"].data_type == "s"
    assert book["Summary"]["A2"].value == "=SUM(A1:A2)"
    assert book["Summary"]["F2"].value.isoformat() == "2026-08-16T09:00:00"
    assert all(sheet.freeze_panes == "A2" for sheet in book)
    assert [row[3:] for row in list(book["Online wide"].values)[1:]] == [
        (0, 1, 3.5),
        (1, 1, -4),
        (1, 2, 6),
        (2, 1, None),
    ]
    assert book["Online tidy"]["J5"].value == "reported_unit_missing"
    assert book["Offline tidy"]["I2"].value == "@tube"
    assert book["Offline wide"]["F2"].value == 4.2


def test_workbook_selection_requires_every_run(client, ingest_auth):
    ids = [create_run("+One"), create_run("-Two")]
    headers = {"Authorization": ingest_auth}
    url = "/api/runs/export.xlsx"
    assert client.post(url, json=[*ids, str(uuid4())], headers=headers).status_code == 404
    for selection in [ids, {"series_representation": "acquisition-v2", "run_ids": ids}]:
        response = client.post(url, json=selection, headers=headers)
        assert response.status_code == 200, response.text
        book = load_workbook(BytesIO(response.content))
        assert [row[0] for row in list(book["Summary"].values)[1:]] == ["+One", "-Two"]
