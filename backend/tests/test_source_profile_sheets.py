"""A staged file taken under a revision only when it holds the table that revision reads (#2287)."""

from collections.abc import Callable
from uuid import UUID

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from app.models.domain import (
    CommandReceipt,
    Job,
    Measurement,
    MeasurementChannel,
    Run,
    StagedSourceFileLayout,
)
from app.services.initiating_authority import initiating_actor
from app.services.jobs import NewJob, enqueue_unreceipted
from app.workers import source_profile_tables
from tests.layout_profile_fixtures import HOURS, SERIES_KEY, document, labelled, value
from tests.planning_fixtures import _design_seed
from tests.planning_fixtures import planning as planning
from tests.source_file_split_fixtures import (
    _approved_tables_loop,
    _drain,
    _drain_approved_tables,
    _outcome,
    _split,
)
from tests.source_file_split_fixtures import splitting as splitting
from tests.test_source_profile_matching import _upload
from tests.unit_resolution_support import keyed
from tests.upload_fixtures import (
    _approved_revision,
    _previewed,
    _profile,
    _propose,
    _stage,
    metric_rule,
)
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


def test_preview_locates_identifiers_and_selected_cells_on_the_profile_sheet(splitting):
    client, _ = splitting
    selected = Sheet(
        [
            ["ID", 202],
            [None, "Time (h)", "Well", "Glucose"],
            [None, "h", None, "mg/L"],
            [None, 0, "A02", 11],
            [None, 0, "A01", 81],
            [None, 1, "A02", 12],
            [None, 1, "A01", 82],
        ]
    )
    staged = _staged(client, {"S3": _table("mg/L"), "S2": selected})
    preview = _previewed(client, {}, staged, _layout("S2", "Glucose"), "UTC")
    read = preview["accounting"]
    assert (read["sheet"], read["first_column"]) == ("S2", 1)
    assert read["preamble_sample"] == [
        {"row": 1, "column": 0, "text": "ID"},
        {"row": 1, "column": 1, "text": "202"},
    ]
    assert read["selected_sample"] == [
        {"row": 5, "column": 1, "text": "0"},
        {"row": 5, "column": 3, "text": "81"},
        {"row": 7, "column": 1, "text": "1"},
        {"row": 7, "column": 3, "text": "82"},
    ]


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


def test_an_approved_scan_and_staging_never_offer_unverified_slots_for_batch_or_split(splitting):
    client, engine = splitting
    header = ["Time (h)", "pH", "Time (h)", "pH"]
    layout = document(header, [HOURS, labelled("A01"), HOURS, labelled("A02", 2)], series="A01")
    layout["container"] = {"kind": "workbook", "sheet": "Data", "header_rows": 1}

    def stage(first, second, reading):
        rows = [["ID", first, "ID", second], header, [0, reading, 0, 7.0], [1, 6.9, 1, 7.1]]
        return _staged(client, {"Data": Sheet(rows)})

    first = stage("A01", "A02", 6.0)
    earlier = stage("A02", "A01", 7.2)
    _, revision = _approved_revision(client, {}, first, layout)
    _drain_approved_tables(engine)
    later = stage("A02", "A01", 7.3)

    assert _listed(client, revision) == {first}
    for staged in (earlier, later):
        inspected = client.get(f"/api/source-files/{staged}/inspection")
        assert [item["kind"] for item in inspected.json()["matches"]] == ["series_review"]
        assert _codes(_batch(client, revision, staged)) == ["layout_not_matched"]
        split = _split_under(client, staged, revision, "Logger")
        assert (split.status_code, split.json()["detail"]) == (422, {"code": "layout_not_matched"})
    assert _split_under(client, first, revision, "Logger").status_code == 202


@pytest.mark.parametrize("case", ["unmerged_group", "row_61", "blank_units", "ascii_cp1252"])
def test_approval_records_the_table_of_an_already_staged_file(splitting, case):
    client, engine = splitting
    media, suffix = XLSX, "xlsx"
    names = ["Time (h)", "Well", "Glucose (g/L)"]
    columns = [HOURS, SERIES_KEY, value()]
    layout = document(names.copy(), columns, series="A01")
    layout["container"] = {"kind": "workbook", "sheet": "Data", "header_rows": 1}
    header = [layout["header"]["find"]]
    if case == "unmerged_group":
        layout["container"]["header_rows"] = 2
        layout["header"]["find"][-1] = "Glucose (g/L) / A"
        header = [names, [None, None, "A"]]
    elif case == "row_61":
        header = [["Instrument export"]] * 60 + header
    elif case == "blank_units":
        layout["units"] = "row_below_header"
        header = [*header, [None, None, None]]
    if case == "ascii_cp1252":
        layout = document(names, columns, encoding="cp1252", series="A01")
        media, suffix = "text/csv", "csv"
        example = (
            "Export – reference\nTime (h),Well,Glucose (g/L)\n0,A01,5\n0,A02,6\n1,A01,7\n".encode(
                "cp1252"
            )
        )
        incoming = b"Time (h),Well,Glucose (g/L)\n0,A01,1\n0,A02,2\n1,A01,3\n"
    else:
        example = workbook({"Data": Sheet([*header, [0, "A01", 5], [0, "A02", 6], [1, "A01", 7]])})
        incoming = workbook({"Data": Sheet([*header, [0, "A01", 1], [0, "A02", 2], [1, "A01", 3]])})
    staged_ids = []
    for name, content in (("incoming", incoming), ("example", example)):
        staged = _stage(client, {}, content=content, filename=f"{name}.{suffix}", media=media)
        assert staged.status_code == 201, staged.text
        staged_ids.append(staged.json()["result"]["id"])
    incoming_id, example_id = staged_ids
    channels = {layout["header"]["find"][-1]: metric_rule("glucose", "g/L")}
    _, revision_id = _approved_revision(client, {}, example_id, layout, channels=channels)

    _drain_approved_tables(engine)

    plan = _batch(client, revision_id, incoming_id)
    listed = _listed(client, revision_id)
    split = _split_under(client, incoming_id, revision_id, "Incoming A01")

    assert (plan.status_code, incoming_id in listed) == (201, True), plan.text
    assert split.status_code == 202, split.text
    _drain(engine, 1)
    outcome = _outcome(client, split.json()["result"]["id"])
    assert [(entry["series"], entry["status"]) for entry in outcome["series"]] == [
        ("A01", "completed")
    ]


def _cp1252_revision(client):
    staged = _stage(client, {}, content=b"Time (h),Glucose (g/L)\n0,1\n1,2\n")
    assert staged.status_code == 201, staged.text
    file_id = staged.json()["result"]["id"]
    layout = document(["Time (h)", "Glucose (g/L)"], [HOURS, value()], encoding="cp1252")
    proposed = _propose(client, {}, file_id, layout)
    assert proposed.status_code == 201, proposed.text
    profile_id = proposed.json()["result"]["id"]
    revision = _profile(client, {}, profile_id)["revisions"][0]
    url = f"/api/source-profiles/{profile_id}/revisions/{revision['id']}/approve"
    body = {"source_file_id": file_id, "preview_digest": revision["preview_digest"]}
    return profile_id, revision["id"], file_id, url, body


def _table_ids(engine):
    with Session(engine) as db:
        return set(db.scalars(select(StagedSourceFileLayout.id)))


def test_approval_replay_queues_one_job_and_a_repeat_scan_keeps_the_same_tables(splitting):
    client, engine = splitting
    _, revision_id, file_id, url, body = _cp1252_revision(client)
    headers = keyed({})

    approved = client.post(url, headers=headers, json=body)
    replayed = client.post(url, headers=headers, json=body)

    assert approved.status_code == replayed.status_code == 200
    assert replayed.headers["Command-Replayed"] == "true"
    assert file_id not in _listed(client, revision_id)
    with Session(engine) as db:
        job = db.scalars(select(Job)).one()
        receipt = db.get_one(CommandReceipt, UUID(approved.headers["Command-Receipt-ID"]))
        assert (job.state, job.payload, job.dedupe_key) == (
            "queued",
            {"revision_id": revision_id, "request_id": approved.headers["X-Request-ID"]},
            revision_id,
        )
        assert (job.workspace_id, job.principal_id, job.receipt_id) == (
            receipt.workspace_id,
            receipt.principal_id,
            receipt.id,
        )
        job_id = job.id

    _drain_approved_tables(engine)
    assert file_id in _listed(client, revision_id)
    after_first = _table_ids(engine)
    with Session(engine) as db:
        first = db.get_one(Job, job_id)
        assert first.state == "succeeded"
        repeated = enqueue_unreceipted(
            db,
            initiating_actor(first),
            NewJob(
                first.kind, first.max_attempts, payload=first.payload, dedupe_key=first.dedupe_key
            ),
        )
        db.commit()

    _drain_approved_tables(engine)
    assert _table_ids(engine) == after_first
    assert file_id in _listed(client, revision_id)
    with Session(engine) as db:
        assert db.get_one(Job, repeated).state == "succeeded"


def test_retiring_a_profile_before_its_approval_job_skips_the_scan(splitting):
    client, engine = splitting
    profile_id, _, _, url, body = _cp1252_revision(client)
    approved = client.post(url, headers=keyed({}), json=body)
    assert approved.status_code == 200, approved.text
    retired = client.post(f"/api/source-profiles/{profile_id}/retire", headers=keyed({}))
    assert retired.status_code == 200, retired.text
    before = _table_ids(engine)

    _drain_approved_tables(engine)

    assert _table_ids(engine) == before
    with Session(engine) as db:
        assert db.scalars(select(Job)).one().state == "succeeded"


def test_a_database_error_requeues_the_job_without_recording_tables(splitting, monkeypatch):
    client, engine = splitting
    _, revision_id, file_id, url, body = _cp1252_revision(client)
    approved = client.post(url, headers=keyed({}), json=body)
    assert approved.status_code == 200, approved.text
    before = _table_ids(engine)

    def database_failure(db, **_):
        db.execute(text("SELECT 1 / 0"))

    monkeypatch.setattr(source_profile_tables, "read_candidate", database_failure)
    assert _approved_tables_loop(engine).run_once()

    assert _table_ids(engine) == before
    assert file_id not in _listed(client, revision_id)
    with Session(engine) as db:
        job = db.scalars(select(Job)).one()
        assert (job.state, job.attempt_count) == ("queued", 1)
        assert job.run_after > job.created_at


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
    client, engine = splitting
    sheets = {"Data": _table("g/L"), "Reference": _table("mg/L", first=30)}
    staged, (data, reference) = _in_order(
        staged_first,
        lambda: _staged(client, sheets),
        lambda: (_revision(client, "Data"), _revision(client, "Reference")),
    )
    _drain_approved_tables(engine, 2)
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
    client, engine = splitting
    workbooks = [
        {"Data": _table("mg/L", first=start), "Reference": _table("mg/L", "Lactate", start)}
        for start in (12, 20)
    ]
    (first, second), (glucose, lactate) = _in_order(
        staged_first,
        lambda: [_staged(client, sheets) for sheets in workbooks],
        lambda: (_revision(client, "Data", "Glucose"), _revision(client, "Reference", "Lactate")),
    )
    _drain_approved_tables(engine, 2)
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
    _drain_approved_tables(engine)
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
