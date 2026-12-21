"""Splitting one staged file into runs, one series each, under one command (#2049)."""

import json
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.api.endpoints import source_file_split
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    CommandReceipt,
    DataSource,
    Experiment,
    ExperimentDesignUnit,
    IngestionJob,
    Measurement,
    Run,
    SourceFileSplitSeries,
    StagedSourceFile,
    UploadedFile,
)
from tests.delegated_fixtures import _bearer, _mint
from tests.delegated_fixtures import delegated as delegated
from tests.layout_profile_fixtures import HOURS, SERIES_KEY, TAG, document, labelled, value
from tests.planning_fixtures import _create, _design_seed
from tests.planning_fixtures import planning as planning
from tests.source_file_split_fixtures import (
    PROFILE,
    _counts,
    _drain,
    _outcome,
    _plate,
    _split,
    _staged,
)
from tests.source_file_split_fixtures import (
    splitting as splitting,
)
from tests.upload_fixtures import _approved_revision, _plain_upload
from tests.workbook_fixtures import Cell, one_sheet

pytestmark = pytest.mark.integration

SHEET = {"container": {"kind": "workbook", "sheet": "Vessel 1", "header_rows": 1}}
ERROR = Cell("#DIV/0!", formula="1/0", error=True)
VESSELS = ["Time (h)", "OD 600", "OD 600"]
WELLS = ["Time (h)", "Well", "Channel", "OD 600"]
SHAPES = {
    "labels": (
        {**document(VESSELS, [HOURS, labelled("A01"), labelled("A02")]), **SHEET},
        [VESSELS, [0, 0.1, ERROR], [1, 0.3, 0.4]],
        [VESSELS, [0, 0.5, 0.6]],
        "'Vessel 1'!C2",
    ),
    "key": (
        {**document(WELLS, [HOURS, SERIES_KEY, TAG, value()], shape="long", units="none"), **SHEET},
        [WELLS, [0, "A01", "OD", 0.1], [0, "A02", "OD", ERROR], [1, "A01", "OD", 0.3]],
        [WELLS, [0, "A01", "OD", 0.5]],
        "'Vessel 1'!D3",
    ),
}


def _run(engine, name: str) -> str:
    with Session(engine) as db:
        run = Run(
            workspace_id=DEVELOPMENT_SANDBOX_ID, name=name, status="completed", timezone="UTC"
        )
        db.add(run)
        db.commit()
        return str(run.id)


def test_a_split_reads_each_chosen_series_into_a_run_a_planned_unit_or_a_new_run(splitting):
    client, engine = splitting
    wells = ["A01", "A02", "A03", "A04", "A05"]
    staged_id = _staged(client, _plate(wells))
    existing = _run(engine, "Existing vessel")
    experiment_id, _, units = _design_seed(client)
    etag = client.get(f"/api/experiments/{experiment_id}").headers["ETag"]
    with Session(engine) as db:
        revision = db.get_one(Experiment, UUID(experiment_id)).record_revision
    rows = [
        {"series": "A01", "run_id": existing},
        {
            "series": "A02",
            "destination": {"experiment_id": experiment_id, "unit_id": units[0]["id"]},
        },
        {
            "series": "A03",
            "destination": {"experiment_id": experiment_id, "unit_id": units[1]["id"]},
        },
        {"series": "A04", "new_run_name": "Plate A04"},
    ]

    split = _split(client, staged_id, rows, key="split-once", etags={experiment_id: etag})

    assert split.status_code == 202, split.text
    split_id = split.json()["result"]["id"]
    assert split.json()["receipt_id"] == split_id
    assert split.json()["operation"] == "source_files.split"
    with Session(engine) as db:
        assert db.get(StagedSourceFile, UUID(staged_id)) is None
        uploaded = db.get_one(UploadedFile, UUID(staged_id))
        sources = db.scalars(
            select(DataSource).where(DataSource.uploaded_file_id == uploaded.id)
        ).all()
        assert len(sources) == 4
        selected = {
            json.loads(source.interpretation_options)["series"]["select"] for source in sources
        }
        assert selected == set(wells[:4])
    _drain(engine, 4)
    outcome = _outcome(client, split_id)
    assert [entry["series"] for entry in outcome["series"]] == wells[:4]
    assert [entry["status"] for entry in outcome["series"]] == ["completed"] * 4
    assert (outcome["active"], outcome["failures"]) == (0, [])
    assert outcome["series"][0]["run"]["id"] == existing
    assert outcome["series"][3]["run"]["name"] == "Plate A04"
    assert [entry["destination"] for entry in outcome["series"]] == [
        None,
        {"experiment_id": experiment_id, "unit_id": units[0]["id"]},
        {"experiment_id": experiment_id, "unit_id": units[1]["id"]},
        None,
    ]
    with Session(engine) as db:
        for entry in outcome["series"]:
            readings = db.scalars(
                select(Measurement.value_numeric).where(
                    Measurement.run_id == UUID(entry["run"]["id"])
                )
            ).all()
            index = wells.index(entry["series"])
            assert sorted(readings) == pytest.approx(
                [0.1 + index / 100 + hour / 10 for hour in range(3)]
            )
        for entry, unit in zip(outcome["series"][1:3], units, strict=True):
            assert (
                str(db.get_one(ExperimentDesignUnit, UUID(unit["id"])).current_run_id)
                == entry["run"]["id"]
            )
        assert db.get_one(Experiment, UUID(experiment_id)).record_revision == revision + 2
        assert db.scalar(select(func.count()).select_from(Run).where(Run.name.like("%A05%"))) == 0
    before = _counts(engine)
    replay = _split(client, staged_id, rows, key="split-once", etags={experiment_id: etag})
    assert replay.status_code == 202, replay.text
    assert replay.headers["Command-Replayed"] == "true"
    assert replay.json()["result"]["id"] == split_id
    assert _counts(engine) == before


@pytest.mark.parametrize(
    "case",
    [
        "series_not_in_file",
        "series_repeated",
        "run_repeated",
        "unit_repeated",
        "run_name_repeated",
        "run_name_taken",
        "run_name_invalid",
    ],
)
def test_a_split_with_a_bad_row_is_refused_whole_naming_the_row_and_creates_nothing(
    splitting, case
):
    client, engine = splitting
    staged_id = _staged(client, _plate(["A01", "A02"]))
    run_id = _run(engine, "Taken name")
    experiment_id, _, units = _design_seed(client)
    etag = client.get(f"/api/experiments/{experiment_id}").headers["ETag"]
    unit = {"experiment_id": experiment_id, "unit_id": units[0]["id"]}
    second = {
        "series_not_in_file": {"series": "Z99", "new_run_name": "Z99"},
        "series_repeated": {"series": "A01", "new_run_name": "Again"},
        "run_repeated": {"series": "A02", "run_id": run_id},
        "unit_repeated": {"series": "A02", "destination": unit},
        "run_name_repeated": {"series": "A02", "new_run_name": "First"},
        "run_name_taken": {"series": "A02", "new_run_name": "Taken name"},
        "run_name_invalid": {"series": "A02", "new_run_name": "   "},
    }[case]
    first = {
        "run_repeated": {"series": "A01", "run_id": run_id},
        "unit_repeated": {"series": "A01", "destination": unit},
    }.get(case, {"series": "A01", "new_run_name": "First"})
    before = _counts(engine)

    refused = _split(client, staged_id, [first, second], etags={experiment_id: etag})

    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == {
        "code": "source_file_split_invalid",
        "errors": [{"pointer": "/rows/1", "code": case, "series": second["series"]}],
        "error_total": 1,
    }
    assert _counts(engine) == before
    assert client.get(f"/api/source-files/{staged_id}").status_code == 200


def test_a_split_hides_a_unit_paired_with_another_visible_study(splitting):
    client, engine = splitting
    staged = _staged(client, _plate(["A01", "A02"]))
    _, _, units = _design_seed(client)
    other = _create(client, key="another-study", name="Other study").json()["result"]["id"]
    rows = [
        {"series": "A01", "run_id": _run(engine, "Visible")},
        {"series": "A02", "destination": {"experiment_id": other, "unit_id": units[0]["id"]}},
    ]
    before = _counts(engine)

    refused = _split(client, staged, rows)

    assert refused.status_code == 404
    assert refused.json()["detail"] == {"code": "not_found"}
    assert _counts(engine) == before


def test_a_split_checks_the_studys_etag_and_refuses_a_bound_unit(splitting):
    client, engine = splitting
    plate = _plate(["A01", "A02"])
    holder = _run(engine, "Holder")
    experiment_id, _, units = _design_seed(client)
    unit = {"experiment_id": experiment_id, "unit_id": units[0]["id"]}
    rows = [{"series": "A01", "run_id": holder}, {"series": "A02", "destination": unit}]
    staged_id = _staged(client, plate)
    before = _counts(engine)

    missing = _split(client, staged_id, rows)
    stale = _split(client, staged_id, rows, etags={experiment_id: '"stale"'})

    assert (missing.status_code, missing.json()["detail"]["code"]) == (428, "precondition_required")
    assert (stale.status_code, stale.json()["detail"]["code"]) == (412, "precondition_failed")
    assert _counts(engine) == before
    etag = client.get(f"/api/experiments/{experiment_id}").headers["ETag"]
    assert _split(client, staged_id, rows, etags={experiment_id: etag}).status_code == 202
    _drain(engine, 2)
    etag = client.get(f"/api/experiments/{experiment_id}").headers["ETag"]
    another_plate = _staged(client, _plate(["A01", "A02"], hours=4))
    again = _split(client, another_plate, rows, etags={experiment_id: etag})
    assert again.status_code == 422, again.text
    assert [(error["pointer"], error["code"]) for error in again.json()["detail"]["errors"]] == [
        ("/rows/1", "unit_bound"),
    ]


def test_a_series_that_fails_a_check_fails_alone_and_the_outcome_groups_it(splitting):
    client, engine = splitting
    wells = ["A01", "A02", "A03", "A04"]
    staged_id = _staged(client, _plate(wells, bad=("A02", 1)))
    rows = [{"series": well, "new_run_name": f"Plate {well}"} for well in wells]

    split = _split(client, staged_id, rows)
    assert split.status_code == 202, split.text
    _drain(engine, 4, refused=1)
    outcome = _outcome(client, split.json()["result"]["id"])

    statuses = {entry["series"]: entry["status"] for entry in outcome["series"]}
    assert statuses.pop("A02") in {"failed", "dead_letter"}
    assert set(statuses.values()) == {"completed"}
    failed = outcome["series"][1]["failure"]
    assert failed["code"] == "value_not_numeric"
    assert "'x' is not a number" in failed["message"]
    assert outcome["failures"] == [{"code": "value_not_numeric", "count": 1, "series": ["A02"]}]
    assert outcome["active"] == 0

    again = _plain_upload(
        client,
        content=_plate(wells, bad=("A02", 1)),
        filename="plate.csv",
        run_id=outcome["series"][1]["run"]["id"],
        layout_profile=json.dumps({**PROFILE, "series": {"select": "A02"}}),
    )
    assert again.status_code == 200, again.text
    assert (again.json()["is_duplicate"], again.json()["status"]) == (True, "failed")
    assert "'x' is not a number" in again.json()["warnings"][0]


def test_a_split_cannot_reuse_duplicate_columns_from_an_unreviewed_block(splitting):
    client, engine = splitting
    layout = document(
        ["Time (h)", "pH", "Other"],
        [HOURS, value(), {"role": "unread", "reason": "other"}],
        series="A",
        blocks={"read": [{"marker": "A"}, {"marker": "B", "header": ["Time (h)", "pH", "pH"]}]},
    )
    data = b"A\nTime (h),pH,Other\n0,7,1\n\nB\nTime (h),pH,pH\n0,6,8\n"
    _, revision = _approved_revision(client, {}, _staged(client, data), layout)
    later = _staged(client, data.replace(b"6,8", b"8,6"))
    before = _counts(engine)
    refused = _split(
        client,
        later,
        [{"series": "B", "new_run_name": "Run B"}],
        layout={"source_profile_revision_id": revision},
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "source_profile_series_review_required"
    assert _counts(engine) == before


@pytest.mark.parametrize("shape", ["labels", "key"])
@pytest.mark.parametrize("read_under", ["inline", "revision"])
def test_a_workbook_error_cell_refuses_a_split_only_when_a_row_names_its_series(
    splitting, read_under, shape
):
    client, engine = splitting
    profile, sheet, example_sheet, cell = SHAPES[shape]
    staged_id = _staged(client, one_sheet(sheet), filename="vessels.xlsx")
    layout = {"layout_profile": profile}
    if read_under == "revision":
        if shape == "labels":
            example = staged_id
        else:
            example = _staged(client, one_sheet(example_sheet), filename="example.xlsx")
        reviewed = {**profile, "series": {"select": "A01"}}
        _, revision_id = _approved_revision(client, {}, example, reviewed)
        layout = {"source_profile_revision_id": revision_id}
    rows = [{"series": well, "new_run_name": f"Vessel {well}"} for well in ("A01", "A02")]
    before = _counts(engine)

    refused = _split(client, staged_id, rows, layout=layout)
    assert refused.status_code == 422, refused.text
    assert (refused.json()["detail"]["code"], refused.json()["detail"]["cell"]) == (
        "layout_cell_error",
        cell,
    )
    assert _counts(engine) == before

    split = _split(client, staged_id, rows[:1], layout=layout)
    assert split.status_code == 202, split.text
    _drain(engine, 1)
    outcome = _outcome(client, split.json()["result"]["id"])
    assert [(entry["series"], entry["status"]) for entry in outcome["series"]] == [
        ("A01", "completed")
    ]
    with Session(engine) as db:
        readings = db.scalars(
            select(Measurement.value_numeric).where(
                Measurement.run_id == UUID(outcome["series"][0]["run"]["id"])
            )
        ).all()
    assert sorted(readings) == pytest.approx([0.1, 0.3])


def test_an_upload_selecting_one_well_reads_past_an_error_cell_in_another_wells_row(splitting):
    client, engine = splitting
    profile, sheet, _, cell = SHAPES["key"]
    runs = {well: _run(engine, f"Well {well}") for well in ("A01", "A02")}
    jobs = {}
    for well, run_id in runs.items():
        uploaded = _plain_upload(
            client,
            content=one_sheet(sheet),
            filename="wells.xlsx",
            run_id=run_id,
            layout_profile=json.dumps({**profile, "series": {"select": well}}),
        )
        assert uploaded.status_code == 202, uploaded.text
        jobs[well] = uploaded.json()["job_id"]

    _drain(engine, 2, refused=1)

    with Session(engine) as db:
        readings = db.scalars(
            select(Measurement.value_numeric).where(Measurement.run_id == UUID(runs["A01"]))
        ).all()
    assert sorted(readings) == pytest.approx([0.1, 0.3])
    failed = client.get(f"/api/ingestions/{jobs['A02']}").json()
    assert (failed["error_code"], failed["safe_error_message"]) == (
        "layout_cell_error",
        f"Cell {cell}, column 'OD 600' holds the error value '#DIV/0!'.",
    )


def test_a_split_that_loses_its_staged_file_to_another_split_is_refused_as_consumed(
    splitting, monkeypatch
):
    client, engine = splitting
    staged_id = _staged(client, _plate(["A01", "A02"]))
    enumerate_series = source_file_split.staged_series

    def consumed_first(size, source, profile, read):
        monkeypatch.setattr(source_file_split, "staged_series", enumerate_series)
        first = _split(client, staged_id, [{"series": "A01", "new_run_name": "First"}])
        assert first.status_code == 202, first.text
        return enumerate_series(size, source, profile, read)

    monkeypatch.setattr(source_file_split, "staged_series", consumed_first)
    lost = _split(client, staged_id, [{"series": "A02", "new_run_name": "Second"}])

    assert lost.status_code == 409, lost.text
    assert lost.json()["detail"]["code"] == "staged_file_consumed"
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(Run).where(Run.name == "Second")) == 0


def test_ninety_six_rows_are_one_split_and_ninety_seven_are_refused(splitting):
    client, engine = splitting
    wells = [f"{row}{column:02d}" for row in "ABCDEFGHI" for column in range(1, 13)][:97]
    staged_id = _staged(client, _plate(wells, hours=1))
    rows = [{"series": well, "new_run_name": f"Plate {well}"} for well in wells]
    before = _counts(engine)

    refused = _split(client, staged_id, rows)
    split = _split(client, staged_id, rows[:96])

    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == {
        "code": "source_file_split_rows_exceeded",
        "limit": 96,
        "found": 97,
    }
    assert split.status_code == 202, split.text
    outcome = _outcome(client, split.json()["result"]["id"])
    assert [entry["series"] for entry in outcome["series"]] == wells[:96]
    assert outcome["active"] == 96
    after = _counts(engine)
    assert [now - then for now, then in zip(after, before, strict=True)] == [1, 96, 96, 96, 96, 1]


def _refused_at_commit(engine, statement: str, parameters: dict) -> str:
    with pytest.raises(DBAPIError) as caught:
        with engine.begin() as connection:
            connection.execute(text(statement), parameters)
    return caught.value.orig.sqlstate


def test_the_database_keeps_a_split_series_immutable_and_tied_to_its_split_receipt(splitting):
    client, engine = splitting
    staged_id = _staged(client, _plate(["A01", "A02"]))
    split = _split(client, staged_id, [{"series": "A01", "new_run_name": "Plate A01"}])
    assert split.status_code == 202, split.text
    plain = _plain_upload(client)
    assert plain.status_code == 202, plain.text
    with Session(engine) as db:
        row = db.scalars(
            select(SourceFileSplitSeries).where(
                SourceFileSplitSeries.receipt_id == UUID(split.json()["receipt_id"])
            )
        ).one()
        job = db.get_one(IngestionJob, UUID(plain.json()["job_id"]))
        upload_receipt = db.scalar(
            select(CommandReceipt.id).where(CommandReceipt.operation == "uploads.create")
        )
        unsplit = {
            "workspace": row.workspace_id,
            "series": "A02",
            "run": db.get_one(DataSource, job.data_source_id).run_id,
            "source": job.data_source_id,
            "job": job.id,
        }
    insert = (
        "INSERT INTO source_file_split_series "
        "(workspace_id, receipt_id, position, series, run_id, data_source_id, job_id) "
        "VALUES (:workspace, :receipt, 1, :series, :run, :source, :job)"
    )

    assert (
        _refused_at_commit(
            engine,
            "UPDATE source_file_split_series SET series = 'A02' WHERE id = :id",
            {"id": row.id},
        )
        == "23514"
    )
    assert _refused_at_commit(engine, insert, {**unsplit, "receipt": upload_receipt}) == "23514"
    assert (
        _refused_at_commit(
            engine,
            insert,
            {
                **unsplit,
                "receipt": row.receipt_id,
                "run": row.run_id,
                "source": row.data_source_id,
                "job": row.job_id,
            },
        )
        == "23505"
    )


def test_the_split_routes_are_denied_to_a_delegated_credential(delegated):
    client, _ = delegated
    secret, _ = _mint(client)
    headers = _bearer(secret)
    staged = uuid4()

    for method, path, body in (
        ("POST", f"/api/source-files/{staged}/split", {"layout_profile": PROFILE, "rows": []}),
        ("GET", f"/api/source-file-splits/{staged}", None),
    ):
        denied = client.request(
            method,
            path,
            headers={**headers, "Content-Type": "application/json", "Idempotency-Key": "k"},
            content=None if body is None else json.dumps(body),
        )
        assert denied.status_code == 403, path
        assert denied.json()["detail"] == {"code": "delegated_route_denied"}, path
