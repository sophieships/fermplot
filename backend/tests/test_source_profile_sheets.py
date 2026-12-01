"""A staged file taken under a revision only when it holds the table that revision reads (#2287)."""

from collections.abc import Callable
from uuid import UUID

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models.domain import Measurement, MeasurementChannel, Run, StagedSourceFileLayout
from tests.layout_profile_fixtures import HOURS, SERIES_KEY, document, value
from tests.planning_fixtures import _design_seed
from tests.planning_fixtures import planning as planning
from tests.source_file_split_fixtures import _drain, _split
from tests.source_file_split_fixtures import splitting as splitting
from tests.test_source_profile_matching import _upload
from tests.unit_resolution_support import keyed
from tests.upload_fixtures import _approved_revision, _stage
from tests.workbook_fixtures import Cell, Sheet, workbook

pytestmark = pytest.mark.integration

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _layout(sheet: str, analyte: str) -> dict:
    body = document(
        ["Time (h)", "Well", analyte],
        [HOURS, SERIES_KEY, value()],
        units="row_below_header",
        series="A01",
    )
    body["container"] = {"kind": "workbook", "sheet": sheet, "header_rows": 1}
    return body


def _table(unit: str, analyte: str = "Glucose", first: float = 12, well: object = None) -> Sheet:
    return Sheet(
        [
            ["Time (h)", "Well", analyte],
            ["h", well, unit],
            [0, "A01", first],
            [1, "A01", first + 2],
            [0, "A02", first - 1],
            [1, "A02", first + 1],
        ]
    )


def _staged(client, sheets: dict[str, Sheet]) -> str:
    response = _stage(client, {}, content=workbook(sheets), filename="plate.xlsx", media=XLSX)
    assert response.status_code == 201, response.text
    return response.json()["result"]["id"]


def _revision(client, sheet: str, analyte: str = "Glucose") -> str:
    example = _staged(client, {sheet: _table("mg/L", analyte)})
    return _approved_revision(client, {}, example, _layout(sheet, analyte), name=sheet)[1]


def _batch(client, revision_id: str, staged_id: str):
    return client.post(
        "/api/source-file-batches",
        headers=keyed({}),
        json={
            "source_profile_revision_id": revision_id,
            "rows": [{"source_file_id": staged_id, "new_run_name": revision_id, "timezone": "UTC"}],
            "experiment_etags": {},
        },
    )


def _split_under(client, staged_id: str, revision_id: str, run_name: str):
    rows = [{"series": "A01", "new_run_name": run_name}]
    return _split(client, staged_id, rows, layout={"source_profile_revision_id": revision_id})


def _listed(client, revision_id: str) -> set[str]:
    params = {"source_profile_revision_id": revision_id}
    listed = client.get("/api/source-files", params=params)
    counted = client.get("/api/source-files/count", params=params)
    assert (listed.status_code, counted.status_code) == (200, 200), listed.text + counted.text
    ids = {row["id"] for row in listed.json()["items"]}
    assert counted.json() == {"count": len(ids)}
    return ids


def _codes(response) -> list[str]:
    assert response.status_code == 422, response.text
    return [error["code"] for error in response.json()["detail"]["errors"]]


def _in_order[Staged, Approved](
    staged_first: bool, stage: Callable[[], Staged], approve: Callable[[], Approved]
) -> tuple[Staged, Approved]:
    if staged_first:
        staged = stage()
        return staged, approve()
    approved = approve()
    return stage(), approved


ORDERS = pytest.mark.parametrize(
    "staged_first", [False, True], ids=["revisions_first", "staged_first"]
)


@ORDERS
def test_a_workbook_is_taken_under_the_revision_whose_sheet_matches_never_another(
    splitting, staged_first
):
    client, _ = splitting
    sheets = {"Data": _table("g/L"), "Reference": _table("mg/L", first=30)}
    staged, (data, reference) = _in_order(
        staged_first,
        lambda: _staged(client, sheets),
        lambda: (_revision(client, "Data"), _revision(client, "Reference")),
    )
    inspection = client.get(f"/api/source-files/{staged}/inspection").json()

    refused_batch = _batch(client, data, staged)
    taken_batch = _batch(client, reference, staged)
    listed = {revision: staged in _listed(client, revision) for revision in (data, reference)}
    refused_split = _split_under(client, staged, data, "Data A01")
    taken_split = _split_under(client, staged, reference, "Reference A01")

    assert [(match["kind"], match["profile"]["name"]) for match in inspection["matches"]] == [
        ("exact", "Reference"),
        ("partial", "Data"),
    ]
    assert _codes(refused_batch) == ["layout_not_matched"]
    assert taken_batch.status_code == 201, taken_batch.text
    assert listed == {data: False, reference: True}
    assert (refused_split.status_code, refused_split.json()) == (
        422,
        {"detail": {"code": "layout_not_matched"}},
    )
    assert taken_split.status_code == 202, taken_split.text


@ORDERS
def test_a_workbook_whose_two_sheets_match_two_revisions_is_taken_under_either(
    splitting, staged_first
):
    client, _ = splitting
    workbooks = [
        {"Data": _table("mg/L", first=start), "Reference": _table("mg/L", "Lactate", start)}
        for start in (12, 20)
    ]
    (first, second), (glucose, lactate) = _in_order(
        staged_first,
        lambda: [_staged(client, sheets) for sheets in workbooks],
        lambda: (_revision(client, "Data", "Glucose"), _revision(client, "Reference", "Lactate")),
    )
    inspection = client.get(f"/api/source-files/{first}/inspection").json()

    batches = [_batch(client, revision, first) for revision in (glucose, lactate)]
    listed = {revision: first in _listed(client, revision) for revision in (glucose, lactate)}
    splits = [
        _split_under(client, first, glucose, "Glucose A01"),
        _split_under(client, second, lactate, "Lactate A01"),
    ]

    assert [(match["kind"], match["profile"]["name"]) for match in inspection["matches"]] == [
        ("exact", "Data"),
        ("exact", "Reference"),
    ]
    assert [batch.status_code for batch in batches] == [201, 201], [b.text for b in batches]
    assert listed == {glucose: True, lactate: True}
    assert [split.status_code for split in splits] == [202, 202], [s.text for s in splits]


@ORDERS
def test_a_file_holding_the_revisions_table_is_taken_and_fails_with_the_reads_refusal(
    splitting, staged_first
):
    client, engine = splitting
    sheets = {"Summary": _table("g/L"), "Data": _table("mg/L", well=Cell("#N/A", error=True))}
    staged, data = _in_order(
        staged_first, lambda: _staged(client, sheets), lambda: _revision(client, "Data")
    )
    inspection = client.get(f"/api/source-files/{staged}/inspection").json()

    listed = staged in _listed(client, data)
    split = _split_under(client, staged, data, "Data A01")
    plan = _batch(client, data, staged)
    assert plan.status_code == 201, plan.text
    batch_id = plan.json()["result"]["id"]
    ingesting = client.post(f"/api/source-file-batches/{batch_id}/ingest")
    _drain(engine, 1, refused=1)
    outcome = client.get(f"/api/source-file-batches/{batch_id}").json()

    assert [(match["kind"], match["profile"]["name"]) for match in inspection["matches"]] == [
        ("partial", "Data")
    ]
    assert listed is True
    assert (split.status_code, split.json()["detail"]["code"]) == (422, "layout_cell_error")
    assert ingesting.status_code == 200, ingesting.text
    assert [(entry["status"], entry["reason"]["code"]) for entry in outcome["files"]] == [
        ("failed", "layout_cell_error")
    ]
    assert outcome["reasons"] == [{"status": "failed", "code": "layout_cell_error", "count": 1}]
    run_id = UUID(outcome["files"][0]["run"]["id"])
    with Session(engine) as db:
        stored = [
            db.scalar(select(func.count()).select_from(model).where(model.run_id == run_id))
            for model in (Measurement, MeasurementChannel)
        ]
    assert stored == [0, 0]


def _run_names(engine, run_ids: list[str]) -> list[str]:
    with Session(engine) as db:
        return list(db.scalars(select(Run.name).where(Run.id.in_(map(UUID, run_ids)))))


def test_two_profiles_reading_two_sheets_of_one_workbook_name_two_runs(splitting):
    client, engine = splitting
    sheets = {"pH 4 (1)": _table("mg/L"), "pH 4 (2)": _table("mg/L", "Lactate")}
    first, second = (_staged(client, sheets) for _ in range(2))
    glucose, lactate = _revision(client, "pH 4 (1)"), _revision(client, "pH 4 (2)", "Lactate")

    uploads = [_upload(client, {}, first, glucose), _upload(client, {}, second, lactate)]

    assert [upload.status_code for upload in uploads] == [202, 202], [u.text for u in uploads]
    assert sorted(_run_names(engine, [upload.json()["run_id"] for upload in uploads])) == [
        "plate (pH 4 (1))",
        "plate (pH 4 (2))",
    ]


def test_a_batch_names_a_units_run_after_its_sheet_only_in_a_workbook_of_several(splitting):
    client, engine = splitting
    data = _revision(client, "Data")
    long_name = f"{'p' * 250}.xlsx"
    several = _stage(
        client,
        {},
        content=workbook({"Data": _table("mg/L", first=40), "Notes": _table("g/L")}),
        filename=long_name,
        media=XLSX,
    ).json()["result"]["id"]
    alone = _staged(client, {"Data": _table("mg/L", first=50)})
    named = _staged(client, {"Data": _table("mg/L", first=60), "Notes": _table("g/L", first=5)})
    experiment_id, _, units = _design_seed(client)
    etag = client.get(f"/api/experiments/{experiment_id}").headers["ETag"]
    rows = [
        {
            "source_file_id": staged,
            "destination": {"experiment_id": experiment_id, "unit_id": unit["id"]},
            "timezone": "UTC",
        }
        for staged, unit in zip((several, alone), units[:2], strict=True)
    ]
    rows.append({"source_file_id": named, "new_run_name": "Chosen", "timezone": "UTC"})
    plan = client.post(
        "/api/source-file-batches",
        headers=keyed({}),
        json={
            "source_profile_revision_id": data,
            "rows": rows,
            "experiment_etags": {experiment_id: etag},
        },
    )
    assert plan.status_code == 201, plan.text
    batch_id = plan.json()["result"]["id"]

    ingesting = client.post(f"/api/source-file-batches/{batch_id}/ingest")
    outcome = client.get(f"/api/source-file-batches/{batch_id}").json()

    assert ingesting.status_code == 200, ingesting.text
    names = [entry["run"]["name"] for entry in outcome["files"]]
    assert names == [f"{'p' * 248} (Data)", "plate", "Chosen"]
    assert len(names[0]) == 255


@pytest.mark.parametrize("name", ["S" * 32, ""], ids=["too_long", "empty"])
def test_a_sheet_no_layout_can_name_leaves_the_workbook_staged_and_taken(splitting, name):
    client, _ = splitting
    data = _revision(client, "Data")
    staged = _staged(client, {"Data": _table("mg/L", first=40), name: _table("mg/L")})

    plan = _batch(client, data, staged)

    assert plan.status_code == 201, plan.text
    assert staged in _listed(client, data)


def test_a_planned_file_holding_no_table_at_ingest_fails_and_stores_nothing(splitting):
    client, engine = splitting
    data = _revision(client, "Data")
    staged = _staged(client, {"Data": _table("mg/L", first=40)})
    plan = _batch(client, data, staged)
    assert plan.status_code == 201, plan.text
    with Session(engine) as db:
        db.execute(
            delete(StagedSourceFileLayout).where(
                StagedSourceFileLayout.staged_source_file_id == UUID(staged)
            )
        )
        db.commit()

    ingesting = client.post(f"/api/source-file-batches/{plan.json()['result']['id']}/ingest")
    outcome = client.get(f"/api/source-file-batches/{plan.json()['result']['id']}").json()

    assert ingesting.status_code == 200, ingesting.text
    assert [(entry["status"], entry["reason"]["code"]) for entry in outcome["files"]] == [
        ("failed", "layout_not_matched")
    ]
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(Measurement)) == 0
