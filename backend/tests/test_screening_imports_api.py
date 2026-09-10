"""Screening import preview, commit and publication against PostgreSQL."""

import json
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import capabilities
from app.core.auth import require_auth
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import (
    COMPANY_HISTORY_ID,
    DEVELOPER_USER_ID,
    DEVELOPMENT_SANDBOX_ID,
)
from app.main import app
from app.models.domain import (
    Acquisition,
    AssayResult,
    DataSource,
    Experiment,
    ExperimentDesignUnit,
    ExperimentUnitBinding,
    MeasurementType,
    RetainedStorageCapacity,
    Run,
    Role,
    Sample,
    ScreeningImportBatch,
    ScreeningImportItem,
    ScientificStorageReservation,
    ServicePrincipal,
    Unit,
    User,
    UserSession,
    WorkspaceMembership,
)
from app.schemas.auth import Principal, WorkspaceAccess
from app.services import screening_publish
from app.workers.screening import ScreeningImportWorker

pytestmark = pytest.mark.integration

WORKSPACE = DEVELOPMENT_SANDBOX_ID


@pytest.fixture
def screening(guarded_database, monkeypatch, tmp_path):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    monkeypatch.setenv("FEATURE_PLANNING_ENABLED", "true")
    monkeypatch.setenv("FEATURE_SCREENING_ENABLED", "true")
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    monkeypatch.setattr(
        capabilities, "IMPLEMENTED_CAPABILITIES", frozenset({"planning", "screening"})
    )
    monkeypatch.setenv("COMMAND_LOCK_TIMEOUT_MS", "500")
    monkeypatch.setenv("COMMAND_STATEMENT_TIMEOUT_MS", "5000")
    import app.services.upload_storage as upload_storage

    monkeypatch.setattr(upload_storage, "DEFAULT_UPLOAD_STORAGE_DIR", tmp_path)
    engine = create_engine(guarded_database.database_url)
    with Session(engine) as db:
        seed_development(db)
        unit = Unit(
            id=uuid4(), symbol="AU-screening", name="screening absorbance", unit_type="test"
        )
        db.add(unit)
        db.flush()
        metric = MeasurementType(
            id=uuid4(),
            code="screening_absorbance",
            name="Screening absorbance",
            data_type="numeric",
            default_unit_id=unit.id,
            is_active=True,
            is_reviewed=True,
            current_version=1,
        )
        db.add(metric)
        db.commit()
        catalogue = {"unit_id": unit.id, "metric_id": metric.id}
    actor = Principal(
        id=DEVELOPER_USER_ID,
        display_name="Developer",
        principal_type="user",
        roles=["scientist"],
        active_workspace=WorkspaceAccess(
            id=WORKSPACE, slug="development-sandbox", name="Sandbox", role="scientist"
        ),
    )
    app.dependency_overrides[require_auth] = lambda: actor
    try:
        with TestClient(app) as client:
            yield client, engine, catalogue
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def _wells(count: int, columns: int) -> list[str]:
    return [
        f"{chr(ord('A') + index // columns)}{index % columns + 1:02d}" for index in range(count)
    ]


def _study(engine, *, placements=(), status="planned") -> UUID:
    with Session(engine) as db:
        experiment = Experiment(
            id=uuid4(),
            workspace_id=WORKSPACE,
            name="Screen",
            experiment_type="optimization",
            status=status,
            record_revision=1,
            context_revision=1,
        )
        db.add(experiment)
        db.flush()
        db.add_all(
            ExperimentDesignUnit(
                id=uuid4(),
                workspace_id=WORKSPACE,
                experiment_id=experiment.id,
                position=index + 1,
                placement=placement,
            )
            for index, placement in enumerate(placements)
        )
        db.commit()
        return experiment.id


def _mapping(catalogue, *, mode="culture_endpoint:v1", plate_format="96", column="od", **extra):
    return {
        "mode": mode,
        "plate_format": plate_format,
        "columns": [
            {
                "column": column,
                "measurement_type_id": str(catalogue["metric_id"]),
                "unit_id": str(catalogue["unit_id"]),
            }
        ],
        **extra,
    }


def _preview(client, experiment_id, csv_text, mapping, filename="plate.csv"):
    return client.post(
        f"/api/experiments/{experiment_id}/imports/preview",
        files={"file": (filename, csv_text.encode("utf-8"), "text/csv")},
        data={"mapping": json.dumps(mapping)},
    )


def _commit(client, preview_body, key="screening-commit-01"):
    return client.post(
        f"/api/imports/{preview_body['batch_id']}/commit",
        headers={"Idempotency-Key": key},
        json={
            "mode": preview_body["mode"],
            "manifest_digest": preview_body["manifest_digest"],
            "expected_record_revision": preview_body["expected_record_revision"],
            "expected_context_revision": preview_body["expected_context_revision"],
        },
    )


def _publish(engine) -> object:
    with Session(engine) as db:
        return ScreeningImportWorker(db, worker_id="test-worker").run_once()


def _culture_csv(wells, plate="P1", extra_columns="", extra_values=""):
    header = f"plate_key,well,sample_code,od{extra_columns}\n"
    rows = "".join(
        f"{plate},{well},S-{index},{0.1 + index / 100:.2f}{extra_values}\n"
        for index, well in enumerate(wells)
    )
    return header + rows


def _counts(engine, experiment_id):
    with Session(engine) as db:
        return db.execute(
            text(
                """
                SELECT
                  (SELECT count(*) FROM runs WHERE experiment_id = :e) AS runs,
                  (SELECT count(*) FROM samples s JOIN runs r ON r.id = s.run_id
                     WHERE r.experiment_id = :e) AS samples,
                  (SELECT count(*) FROM assay_results a JOIN runs r ON r.id = a.run_id
                     WHERE r.experiment_id = :e) AS results,
                  (SELECT count(*) FROM acquisitions a JOIN runs r ON r.id = a.run_id
                     WHERE r.experiment_id = :e) AS acquisitions,
                  (SELECT count(*) FROM data_sources d JOIN runs r ON r.id = d.run_id
                     WHERE r.experiment_id = :e) AS sources,
                  (SELECT count(*) FROM experiment_unit_bindings WHERE experiment_id = :e)
                    AS bindings
                """
            ),
            {"e": str(experiment_id)},
        ).mappings().one()


def test_a_96_well_culture_plate_publishes_one_run_per_well(screening):
    client, engine, catalogue = screening
    wells = _wells(96, 12)
    experiment_id = _study(engine, placements=[f"P1/{well}" for well in wells])

    preview = _preview(client, experiment_id, _culture_csv(wells), _mapping(catalogue))
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["problem_total"] == 0
    assert body["row_count"] == 96
    assert {cell["state"] for cell in body["plate"]} == {"planned_unexecuted"}

    accepted = _commit(client, body)
    assert accepted.status_code == 202, accepted.text
    assert accepted.json()["state"] == "queued"

    outcome = _publish(engine)
    assert outcome.state == "published", outcome

    counts = _counts(engine, experiment_id)
    assert dict(counts) == {
        "runs": 96,
        "samples": 96,
        "results": 96,
        "acquisitions": 96,
        "sources": 96,
        "bindings": 96,
    }
    with Session(engine) as db:
        kinds = set(
            db.execute(
                select(Run.execution_kind).where(Run.experiment_id == experiment_id)
            ).scalars()
        )
        revisions = set(
            db.execute(
                select(Run.data_revision).where(Run.experiment_id == experiment_id)
            ).scalars()
        )
        experiment = db.get(Experiment, experiment_id)
        batch = db.get(ScreeningImportBatch, UUID(body["batch_id"]))
    assert kinds == {"culture_well"}
    assert revisions == {1}
    assert (experiment.record_revision, experiment.context_revision) == (2, 2)
    assert experiment.status == "active"
    assert batch.result_manifest["counts"] == {
        "rows": 96,
        "runs_created": 96,
        "runs_affected": 96,
        "samples": 96,
        "acquisitions": 96,
        "assay_results": 96,
    }


@pytest.mark.parametrize("plate", ["P1", "😀" * 116])
def test_a_384_well_culture_plate_publishes_every_well(screening, plate):
    client, engine, catalogue = screening
    wells = _wells(384, 24)
    experiment_id = _study(engine, placements=[f"{plate}/{well}" for well in wells])

    body = _preview(
        client, experiment_id, _culture_csv(wells, plate=plate), _mapping(catalogue, plate_format="384")
    ).json()
    assert body["problem_total"] == 0
    assert _commit(client, body).status_code == 202
    assert _publish(engine).state == "published"

    assert _counts(engine, experiment_id)["runs"] == 384


def test_a_row_without_a_planned_unit_blocks_the_whole_batch(screening):
    client, engine, catalogue = screening
    wells = _wells(384, 24)
    experiment_id = _study(
        engine, placements=[f"P1/{well}" for index, well in enumerate(wells) if index != 191]
    )

    body = _preview(
        client, experiment_id, _culture_csv(wells), _mapping(catalogue, plate_format="384")
    ).json()
    assert body["row_count"] == 384
    assert body["problem_total"] == 1
    assert body["problems"][0]["code"] == "target_unit_missing"
    assert body["problems"][0]["row"] == 193

    refused = _commit(client, body)
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "screening_import_has_problems"
    assert dict(_counts(engine, experiment_id)) == {
        "runs": 0,
        "samples": 0,
        "results": 0,
        "acquisitions": 0,
        "sources": 0,
        "bindings": 0,
    }


def test_the_same_well_twice_after_normalization_is_one_problem(screening):
    client, engine, catalogue = screening
    experiment_id = _study(engine, placements=["P1/A01", "P1/A02"])

    body = _preview(
        client,
        experiment_id,
        "plate_key,well,sample_code,od\nP1,A1,S-1,0.2\nP1,a01,S-2,0.3\n",
        _mapping(catalogue),
    ).json()

    assert [problem["code"] for problem in body["problems"]] == ["well_duplicate"]
    assert body["row_count"] == 1


def test_a_mixed_file_reports_every_bad_cell_and_admits_nothing(screening):
    client, engine, catalogue = screening
    experiment_id = _study(engine, placements=["P1/A01", "P1/A02", "P1/A03"])

    body = _preview(
        client,
        experiment_id,
        "plate_key,well,sample_code,od\nP1,A1,S-1,0.2\nP1,A2,S-2,oops\nP1,A3,S-3,inf\n",
        _mapping(catalogue),
    ).json()

    assert [problem["code"] for problem in body["problems"]] == [
        "value_not_numeric",
        "row_without_observation",
        "value_nonfinite",
        "row_without_observation",
    ]
    assert _commit(client, body).status_code == 409


def test_an_unknown_mapped_unit_blocks_the_commit(screening):
    client, engine, catalogue = screening
    experiment_id = _study(engine, placements=["P1/A01"])
    mapping = _mapping(catalogue)
    mapping["columns"][0]["unit_id"] = str(uuid4())

    body = _preview(
        client, experiment_id, "plate_key,well,sample_code,od\nP1,A1,S-1,0.2\n", mapping
    ).json()

    assert [problem["code"] for problem in body["problems"]] == ["unit_unknown"]


@pytest.mark.parametrize(
    "columns,row,frame,hours,absolute,origin",
    [
        ("", "", "absent", None, False, False),
        (",sample_time_hours", ",24.5", "relative", 24.5, False, False),
        (",sample_ts_utc", ",2026-03-01T12:00:00Z", "absolute", None, True, False),
        (
            ",sample_time_hours,sample_ts_utc,run_origin_ts_utc",
            ",24,2026-03-02T12:00:00Z,2026-03-01T12:00:00Z",
            "anchored",
            24.0,
            True,
            True,
        ),
    ],
)
def test_time_rules_reach_the_published_sample_and_run(
    screening, columns, row, frame, hours, absolute, origin
):
    client, engine, catalogue = screening
    experiment_id = _study(engine, placements=["P1/A01"])

    body = _preview(
        client,
        experiment_id,
        f"plate_key,well,sample_code,od{columns}\nP1,A1,S-1,0.2{row}\n",
        _mapping(catalogue),
    ).json()
    assert body["problem_total"] == 0
    assert _commit(client, body).status_code == 202
    assert _publish(engine).state == "published"

    with Session(engine) as db:
        run = db.execute(select(Run).where(Run.experiment_id == experiment_id)).scalar_one()
        sample = db.execute(select(Sample).where(Sample.run_id == run.id)).scalar_one()
        source = db.execute(
            select(DataSource).where(DataSource.run_id == run.id)
        ).scalar_one()
        item = db.execute(
            select(ScreeningImportItem).where(ScreeningImportItem.published_run_id == run.id)
        ).scalar_one()
    assert item.source_time["frame"] == frame
    assert sample.sample_time_hours == hours
    assert (sample.sample_ts_utc is not None) == absolute
    assert (run.origin_ts_utc is not None) == origin
    assert run.origin_kind == ("declared" if origin else None)
    assert source.origin_provenance == ("relative_frame" if frame == "relative" else None)


def test_a_culture_well_is_a_placement_not_a_replicate_label(screening):
    client, engine, catalogue = screening
    experiment_id = _study(engine, placements=["P1/A01", "P1/B07"])

    body = _preview(
        client,
        experiment_id,
        "plate_key,well,sample_code,od\nP1,A1,S-1,0.2\nP1,B7,S-2,0.3\n",
        _mapping(catalogue),
    ).json()
    assert body["problem_total"] == 0, body["problems"]
    assert _commit(client, body).status_code == 202
    assert _publish(engine).state == "published"

    with Session(engine) as db:
        placed = db.execute(
            text(
                "SELECT a.placement->>'kind' AS kind, a.placement->>'well' AS well,"
                " a.technical_replicate_label AS label FROM acquisitions a"
                " JOIN runs r ON r.id = a.run_id WHERE r.experiment_id = :e"
                " ORDER BY a.placement->>'well'"
            ),
            {"e": str(experiment_id)},
        ).mappings().all()
    assert [dict(row) for row in placed] == [
        {"kind": "culture_well", "well": "A01", "label": None},
        {"kind": "culture_well", "well": "B07", "label": None},
    ]


def test_a_relative_culture_row_records_the_declared_origin_on_its_run(screening):
    client, engine, catalogue = screening
    experiment_id = _study(engine, placements=["P1/A01"])

    body = _preview(
        client,
        experiment_id,
        "plate_key,well,sample_code,sample_time_hours,run_origin_ts_utc,od\n"
        "P1,A1,S-1,24.5,2026-03-01T12:00:00Z,0.2\n",
        _mapping(catalogue),
    ).json()
    assert body["problem_total"] == 0, body["problems"]
    assert _commit(client, body).status_code == 202
    assert _publish(engine).state == "published"

    with Session(engine) as db:
        origin = db.execute(
            text(
                "SELECT r.origin_ts_utc, r.origin_kind, s.sample_time_hours, s.sample_ts_utc,"
                " d.origin_provenance FROM runs r"
                " JOIN samples s ON s.run_id = r.id JOIN data_sources d ON d.run_id = r.id"
                " WHERE r.experiment_id = :e"
            ),
            {"e": str(experiment_id)},
        ).mappings().one()
    assert dict(origin) == {
        "origin_ts_utc": datetime(2026, 3, 1, 12, tzinfo=timezone.utc),
        "origin_kind": "declared",
        "sample_time_hours": 24.5,
        "sample_ts_utc": None,
        "origin_provenance": "relative_frame",
    }


def _sample_assay_study(engine, *, wells, samples=("S-1",)):
    experiment_id = _study(engine, placements=[])
    with Session(engine) as db:
        run = Run(
            id=uuid4(),
            workspace_id=WORKSPACE,
            experiment_id=experiment_id,
            name="Reference culture",
            status="completed",
            execution_kind="vessel",
        )
        db.add(run)
        db.flush()
        db.add_all(
            Sample(id=uuid4(), run_id=run.id, sample_code=code, time_source="manual")
            for code in samples
        )
        db.commit()
        return experiment_id, run.id


def _assay_csv(rows, plate="AP1"):
    header = "sample_id,assay_plate_key,well,technical_replicate_id,od\n"
    return header + "".join(
        f"{sample},{plate},{well},{replicate},{value}\n" for sample, well, replicate, value in rows
    )


def test_several_technical_wells_of_one_sample_share_it_and_add_no_run(screening):
    client, engine, catalogue = screening
    experiment_id, run_id = _sample_assay_study(engine, wells=3)
    mapping = _mapping(catalogue, mode="sample_assay:v1", plate_format="384")

    body = _preview(
        client,
        experiment_id,
        _assay_csv(
            [
                ("S-1", "A01", "r1", "0.2"),
                ("S-1", "A02", "r2", "0.21"),
                ("S-1", "A03", "r3", "0.19"),
            ]
        ),
        mapping,
    ).json()
    assert body["problem_total"] == 0
    assert body["plate"] == []
    assert _commit(client, body).status_code == 202
    assert _publish(engine).state == "published"

    counts = _counts(engine, experiment_id)
    assert counts["runs"] == 1
    assert counts["samples"] == 1
    assert counts["results"] == 3
    assert counts["acquisitions"] == 3
    assert counts["sources"] == 1
    assert counts["bindings"] == 0
    with Session(engine) as db:
        run = db.get(Run, run_id)
        experiment = db.get(Experiment, experiment_id)
        acquisitions = db.execute(
            select(Acquisition).where(Acquisition.run_id == run_id).order_by(Acquisition.created_at)
        ).scalars().all()
        origins = set(
            db.execute(
                select(AssayResult.observation_origin["kind"].astext).where(
                    AssayResult.run_id == run_id
                )
            ).scalars()
        )
    assert run.execution_kind == "vessel"
    assert run.data_revision == 1
    assert (experiment.record_revision, experiment.context_revision) == (1, 1)
    assert sorted(row.technical_replicate_label for row in acquisitions) == ["r1", "r2", "r3"]
    assert {row.placement["well"] for row in acquisitions} == {"A01", "A02", "A03"}
    assert origins == {"assay_result"}


def test_a_target_sample_outside_the_batch_workspace_is_a_named_permanent_failure(screening):
    client, engine, catalogue = screening
    experiment_id, run_id = _sample_assay_study(engine, wells=1)
    body = _preview(
        client,
        experiment_id,
        _assay_csv([("S-1", "A01", "r1", "0.2")]),
        _mapping(catalogue, mode="sample_assay:v1", plate_format="384"),
    ).json()

    with Session(engine) as db:
        foreign_run = Run(
            id=uuid4(),
            workspace_id=COMPANY_HISTORY_ID,
            name="Another workspace's run",
            status="completed",
        )
        db.add(foreign_run)
        db.flush()
        foreign_sample = Sample(
            id=uuid4(), run_id=foreign_run.id, sample_code="S-1", time_source="manual"
        )
        db.add(foreign_sample)
        db.commit()
        foreign = (foreign_sample.id, foreign_run.id)

    with Session(engine) as db:
        batch = db.get(ScreeningImportBatch, UUID(body["batch_id"]))
        item = db.execute(
            select(ScreeningImportItem).where(ScreeningImportItem.batch_id == batch.id)
        ).scalar_one()
        assert screening_publish.target_sample(db, batch, item).run_id == run_id

        elsewhere = ScreeningImportItem(
            source_row_number=item.source_row_number,
            target_sample_id=foreign[0],
            target_run_id=foreign[1],
        )
        with pytest.raises(screening_publish.ScreeningPublicationError) as caught:
            screening_publish.target_sample(db, batch, elsewhere)

    assert caught.value.code == "target_sample_missing"
    assert caught.value.permanent


def test_an_acquisition_instant_is_kept_on_the_acquisition_not_the_sample(screening):
    client, engine, catalogue = screening
    experiment_id, run_id = _sample_assay_study(engine, wells=1)

    body = _preview(
        client,
        experiment_id,
        "sample_id,assay_plate_key,well,technical_replicate_id,acquisition_ts_utc,od\n"
        "S-1,AP1,A01,r1,2026-03-04T09:30:00Z,0.2\n",
        _mapping(catalogue, mode="sample_assay:v1", plate_format="384"),
    ).json()
    assert body["problem_total"] == 0, body["problems"]
    assert _commit(client, body).status_code == 202
    assert _publish(engine).state == "published"

    with Session(engine) as db:
        recorded = db.execute(
            text(
                "SELECT a.acquired_ts_utc, s.sample_ts_utc, s.sample_time_hours"
                " FROM acquisitions a JOIN samples s ON s.run_id = a.run_id"
                " WHERE a.run_id = :r AND a.placement IS NOT NULL"
            ),
            {"r": str(run_id)},
        ).mappings().one()
    assert dict(recorded) == {
        "acquired_ts_utc": datetime(2026, 3, 4, 9, 30, tzinfo=timezone.utc),
        "sample_ts_utc": None,
        "sample_time_hours": None,
    }


def test_a_second_acquisition_of_the_same_sample_appends_and_never_overwrites(screening):
    client, engine, catalogue = screening
    experiment_id, run_id = _sample_assay_study(engine, wells=1)
    mapping = _mapping(catalogue, mode="sample_assay:v1", plate_format="384")

    for plate, replicate, key in (("AP1", "r1", "first"), ("AP2", "r2", "second")):
        body = _preview(
            client,
            experiment_id,
            _assay_csv([("S-1", "A01", replicate, "0.2")], plate=plate),
            mapping,
            filename=f"{plate}.csv",
        ).json()
        assert body["problem_total"] == 0, body["problems"]
        assert _commit(client, body, key=f"screening-{key}").status_code == 202
        assert _publish(engine).state == "published"

    with Session(engine) as db:
        sample_codes = db.execute(
            select(Sample.sample_code).where(Sample.run_id == run_id)
        ).scalars().all()
        run = db.get(Run, run_id)
    assert sample_codes == ["S-1"]
    assert _counts(engine, experiment_id)["results"] == 2
    assert run.data_revision == 2


def test_repeating_a_replicate_identity_is_a_conflict_not_a_new_replicate(screening):
    client, engine, catalogue = screening
    experiment_id, _ = _sample_assay_study(engine, wells=1)
    mapping = _mapping(catalogue, mode="sample_assay:v1", plate_format="384")

    first = _preview(
        client, experiment_id, _assay_csv([("S-1", "A01", "r1", "0.2")]), mapping
    ).json()
    assert _commit(client, first).status_code == 202
    assert _publish(engine).state == "published"

    repeat = _preview(
        client,
        experiment_id,
        _assay_csv([("S-1", "A01", "r1", "0.9")]),
        mapping,
        filename="again.csv",
    ).json()
    assert [problem["code"] for problem in repeat["problems"]] == ["replicate_identity_replayed"]


def test_one_replicate_identity_in_two_wells_is_refused_in_the_file(screening):
    client, engine, catalogue = screening
    experiment_id, _ = _sample_assay_study(engine, wells=1)

    body = _preview(
        client,
        experiment_id,
        _assay_csv([("S-1", "A01", "r1", "0.2"), ("S-1", "A02", "r1", "0.3")]),
        _mapping(catalogue, mode="sample_assay:v1", plate_format="384"),
    ).json()

    assert [problem["code"] for problem in body["problems"]] == ["replicate_identity_duplicate"]
    assert body["problems"][0]["row"] == 3
    assert body["row_count"] == 1
    assert _commit(client, body).status_code == 409


def test_a_published_replicate_identity_cannot_return_in_another_well(screening):
    client, engine, catalogue = screening
    experiment_id, run_id = _sample_assay_study(engine, wells=1)
    mapping = _mapping(catalogue, mode="sample_assay:v1", plate_format="384")

    first = _preview(
        client, experiment_id, _assay_csv([("S-1", "A01", "r1", "0.2")]), mapping
    ).json()
    assert _commit(client, first).status_code == 202
    assert _publish(engine).state == "published"

    repeat = _preview(
        client,
        experiment_id,
        _assay_csv([("S-1", "A02", "r1", "0.9")]),
        mapping,
        filename="moved.csv",
    ).json()

    assert [problem["code"] for problem in repeat["problems"]] == ["replicate_identity_replayed"]
    with Session(engine) as db:
        acquisitions = db.execute(
            text("SELECT count(*) FROM acquisitions WHERE run_id = :r"), {"r": str(run_id)}
        ).scalar_one()
    assert acquisitions == 1


def test_an_unknown_sample_reference_names_itself(screening):
    client, engine, catalogue = screening
    experiment_id, _ = _sample_assay_study(engine, wells=1)

    body = _preview(
        client,
        experiment_id,
        _assay_csv([("S-missing", "A01", "r1", "0.2")]),
        _mapping(catalogue, mode="sample_assay:v1", plate_format="384"),
    ).json()

    assert [problem["code"] for problem in body["problems"]] == ["target_sample_missing"]


TWO_WELL_CSV = "plate_key,well,sample_code,od\nP1,A1,S-1,0.2\nP1,A2,S-2,0.3\n"


def _admit_two_wells(client, engine, catalogue):
    experiment_id = _study(engine, placements=["P1/A01", "P1/A02"])
    body = _preview(client, experiment_id, TWO_WELL_CSV, _mapping(catalogue)).json()
    assert _commit(client, body).status_code == 202
    return experiment_id, body


def _bind_second_well_by_hand(engine, experiment_id):

    with Session(engine) as db:
        unit = db.execute(
            select(ExperimentDesignUnit).where(
                ExperimentDesignUnit.experiment_id == experiment_id,
                ExperimentDesignUnit.placement == "P1/A02",
            )
        ).scalar_one()
        intruder = Run(
            id=uuid4(),
            workspace_id=WORKSPACE,
            experiment_id=experiment_id,
            name="Manual run",
            status="completed",
        )
        db.add(intruder)
        db.flush()
        unit.current_run_id = intruder.id
        db.add(
            ExperimentUnitBinding(
                id=uuid4(),
                workspace_id=WORKSPACE,
                experiment_id=experiment_id,
                unit_id=unit.id,
                run_id=intruder.id,
                bound_at=datetime.now(timezone.utc),
            )
        )
        db.commit()


def test_a_target_bound_after_the_preview_fails_the_batch_and_writes_nothing(screening):
    client, engine, catalogue = screening
    experiment_id, _ = _admit_two_wells(client, engine, catalogue)
    _bind_second_well_by_hand(engine, experiment_id)

    outcome = _publish(engine)

    assert outcome.state == "failed"
    assert outcome.failure_code == "targets_changed"
    counts = _counts(engine, experiment_id)
    assert (counts["samples"], counts["results"]) == (0, 0)
    assert (counts["runs"], counts["bindings"]) == (1, 1)


def test_a_failed_batch_is_revalidated_in_place_with_its_failure_cleared(screening):
    client, engine, catalogue = screening
    experiment_id, admitted = _admit_two_wells(client, engine, catalogue)
    _bind_second_well_by_hand(engine, experiment_id)
    assert _publish(engine).failure_code == "targets_changed"

    again = _preview(client, experiment_id, TWO_WELL_CSV, _mapping(catalogue))

    assert again.status_code == 200
    assert again.json()["batch_id"] == admitted["batch_id"]
    assert again.json()["state"] == "previewed"
    assert [problem["code"] for problem in again.json()["problems"]] == ["target_unit_bound"]
    with Session(engine) as db:
        cleared = db.execute(
            text(
                "SELECT failure_code IS NULL AS no_code, failure_detail IS NULL AS no_detail"
                " FROM screening_import_batches WHERE id = :b"
            ),
            {"b": admitted["batch_id"]},
        ).one()
    assert (cleared.no_code, cleared.no_detail) == (True, True)


def test_a_completed_commit_repeats_into_the_original_manifest(screening):
    client, engine, catalogue = screening
    experiment_id = _study(engine, placements=["P1/A01"])
    body = _preview(
        client, experiment_id, "plate_key,well,sample_code,od\nP1,A1,S-1,0.2\n", _mapping(catalogue)
    ).json()
    assert _commit(client, body).status_code == 202
    assert _publish(engine).state == "published"

    result = client.get(f"/api/imports/{body['batch_id']}/result")
    assert result.status_code == 200
    original = result.json()

    again = _commit(client, body, key="screening-commit-repeat")
    assert again.status_code in {200, 202}
    assert again.json()["state"] == "published"
    assert client.get(f"/api/imports/{body['batch_id']}/result").json() == original
    assert _counts(engine, experiment_id)["runs"] == 1


def test_a_second_preview_of_the_same_identity_retains_one_file(screening):
    client, engine, catalogue = screening
    experiment_id = _study(engine, placements=["P1/A01"])
    csv_text = "plate_key,well,sample_code,od\nP1,A1,S-1,0.2\n"

    first = _preview(client, experiment_id, csv_text, _mapping(catalogue)).json()
    second = _preview(client, experiment_id, csv_text, _mapping(catalogue)).json()

    assert first["batch_id"] == second["batch_id"]
    with Session(engine) as db:
        files = db.execute(
            text("SELECT count(*) FROM uploaded_files WHERE workspace_id = :w"),
            {"w": str(WORKSPACE)},
        ).scalar_one()
        items = db.execute(
            select(ScreeningImportItem).where(
                ScreeningImportItem.batch_id == UUID(first["batch_id"])
            )
        ).scalars().all()
    assert files == 1
    assert len(items) == 1


def test_a_second_preview_cannot_de_admit_a_queued_batch(screening):
    client, engine, catalogue = screening
    experiment_id = _study(engine, placements=["P1/A01"])
    csv_text = "plate_key,well,sample_code,od\nP1,A1,S-1,0.2\n"
    body = _preview(client, experiment_id, csv_text, _mapping(catalogue)).json()
    assert _commit(client, body).status_code == 202

    refused = _preview(client, experiment_id, csv_text, _mapping(catalogue))

    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "screening_import_running"
    with Session(engine) as db:
        admitted = db.execute(
            text(
                "SELECT state, receipt_id IS NOT NULL AS admitted, committed_at IS NOT NULL"
                " AS committed, (SELECT count(*) FROM screening_import_items"
                " WHERE batch_id = b.id) AS items FROM screening_import_batches b"
                " WHERE b.id = :b"
            ),
            {"b": body["batch_id"]},
        ).mappings().one()
    assert dict(admitted) == {"state": "queued", "admitted": True, "committed": True, "items": 1}
    assert _publish(engine).state == "published"


def _retained_path(engine):
    from app.services.upload_storage import resolve_upload_path

    with Session(engine) as db:
        stored = db.execute(
            text("SELECT file_path FROM uploaded_files WHERE workspace_id = :w"),
            {"w": str(WORKSPACE)},
        ).scalar_one()
    return resolve_upload_path(stored)


def _capacity(engine, tmp_path, *, minimum_free_bytes=0):
    with Session(engine) as db:
        db.add(
            RetainedStorageCapacity(
                id=1,
                volume_device=tmp_path.stat().st_dev,
                minimum_free_bytes=minimum_free_bytes,
                measurement_digest="a" * 64,
            )
        )
        db.commit()


def _storage_ledger(engine):
    with Session(engine) as db:
        reservations = [
            (row.purpose, row.state, row.byte_ceiling, row.remaining_bytes, row.workspace_id)
            for row in db.execute(select(ScientificStorageReservation)).scalars()
        ]
        reserved = db.execute(select(RetainedStorageCapacity.reserved_bytes)).scalar()
        counts = db.execute(
            text(
                "SELECT (SELECT count(*) FROM uploaded_files WHERE workspace_id = :w) AS files,"
                " (SELECT count(*) FROM screening_import_batches) AS batches"
            ),
            {"w": str(WORKSPACE)},
        ).one()
    return reservations, reserved, counts.files, counts.batches


def test_a_preview_charges_its_bytes_through_the_upload_reservation(screening, tmp_path):
    client, engine, catalogue = screening
    _capacity(engine, tmp_path)
    experiment_id = _study(engine, placements=["P1/A01"])
    csv_text = "plate_key,well,sample_code,od\nP1,A1,S-1,0.2\n"

    first = _preview(client, experiment_id, csv_text, _mapping(catalogue))
    second = _preview(client, experiment_id, csv_text, _mapping(catalogue))

    assert (first.status_code, second.status_code) == (200, 200)
    reservations, reserved, files, batches = _storage_ledger(engine)
    assert (files, batches, reserved) == (1, 1, 0)
    assert reservations == [("upload", "published", len(csv_text), 0, WORKSPACE)]
    assert _retained_path(engine).read_bytes() == csv_text.encode("utf-8")


def test_a_preview_is_refused_when_the_retained_volume_has_no_headroom(screening, tmp_path):
    client, engine, catalogue = screening
    _capacity(engine, tmp_path, minimum_free_bytes=2**62)
    experiment_id = _study(engine, placements=["P1/A01"])

    refused = _preview(
        client, experiment_id, "plate_key,well,sample_code,od\nP1,A1,S-1,0.2\n", _mapping(catalogue)
    )

    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "retained_capacity_exhausted"
    assert _storage_ledger(engine) == ([], 0, 0, 0)
    assert not (tmp_path / "screening-imports").exists()


def test_bytes_that_are_not_text_are_refused_before_anything_is_retained(screening, tmp_path):
    client, engine, catalogue = screening
    experiment_id = _study(engine, placements=["P1/A01"])
    png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + bytes(17) + bytes(range(256)) * 4

    refused = client.post(
        f"/api/experiments/{experiment_id}/imports/preview",
        files={"file": ("plate.csv", png, "text/csv")},
        data={"mapping": json.dumps(_mapping(catalogue))},
    )

    assert refused.status_code == 415
    assert refused.json()["detail"] == {
        "code": "screening_media_type_unsupported",
        "detected": "image/png",
    }
    assert _storage_ledger(engine)[2:] == (0, 0)
    assert not (tmp_path / "screening-imports").exists()


def test_a_filename_the_retained_row_cannot_hold_is_refused_not_a_server_error(screening):
    client, engine, catalogue = screening
    experiment_id = _study(engine, placements=["P1/A01"])

    refused = _preview(
        client,
        experiment_id,
        "plate_key,well,sample_code,od\nP1,A1,S-1,0.2\n",
        _mapping(catalogue),
        filename="p" * 252 + ".csv",
    )

    assert refused.status_code == 422
    assert refused.json()["detail"]["code"] == "screening_filename_invalid"
    assert _storage_ledger(engine)[2:] == (0, 0)


def test_tampering_with_the_retained_file_refuses_the_commit(screening):
    client, engine, catalogue = screening
    experiment_id = _study(engine, placements=["P1/A01"])
    body = _preview(
        client, experiment_id, "plate_key,well,sample_code,od\nP1,A1,S-1,0.2\n", _mapping(catalogue)
    ).json()

    _retained_path(engine).write_text("plate_key,well,sample_code,od\nP1,A1,S-1,9.9\n")

    refused = _commit(client, body)
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "retained_source_changed"
    with Session(engine) as db:
        state = db.execute(
            text("SELECT state FROM screening_import_batches WHERE id = :b"),
            {"b": body["batch_id"]},
        ).scalar_one()
    assert state == "previewed"
    assert _publish(engine) is None
    assert _counts(engine, experiment_id)["runs"] == 0


def test_a_retained_file_truncated_after_the_commit_refuses_the_publication(screening):
    client, engine, catalogue = screening
    experiment_id = _study(engine, placements=["P1/A01"])
    body = _preview(
        client, experiment_id, "plate_key,well,sample_code,od\nP1,A1,S-1,0.2\n", _mapping(catalogue)
    ).json()
    assert _commit(client, body).status_code == 202

    _retained_path(engine).write_text("plate_key,well,sample_code,od\n")

    outcome = _publish(engine)
    assert outcome.failure_code == "retained_source_changed"
    assert _counts(engine, experiment_id)["runs"] == 0


def test_revoked_membership_at_publication_writes_no_scientific_row(screening):
    client, engine, catalogue = screening
    experiment_id = _study(engine, placements=["P1/A01"])
    body = _preview(
        client, experiment_id, "plate_key,well,sample_code,od\nP1,A1,S-1,0.2\n", _mapping(catalogue)
    ).json()
    assert _commit(client, body).status_code == 202

    with Session(engine) as db:
        membership = db.execute(
            select(WorkspaceMembership).where(
                WorkspaceMembership.workspace_id == WORKSPACE,
                WorkspaceMembership.user_id == DEVELOPER_USER_ID,
            )
        ).scalar_one()
        membership.is_active = False
        db.commit()

    outcome = _publish(engine)
    assert outcome.failure_code == "authority_revoked"
    assert _counts(engine, experiment_id)["runs"] == 0
    with Session(engine) as db:
        batch = db.get(ScreeningImportBatch, UUID(body["batch_id"]))
    assert batch.state == "failed"
    assert batch.result_manifest is None


def test_an_expired_preview_cannot_be_committed(screening):
    client, engine, catalogue = screening
    experiment_id = _study(engine, placements=["P1/A01"])
    body = _preview(
        client, experiment_id, "plate_key,well,sample_code,od\nP1,A1,S-1,0.2\n", _mapping(catalogue)
    ).json()
    with Session(engine) as db:
        batch = db.get(ScreeningImportBatch, UUID(body["batch_id"]))
        batch.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()

    refused = _commit(client, body)
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "screening_preview_expired"


def test_a_stale_experiment_revision_refuses_the_commit(screening):
    client, engine, catalogue = screening
    experiment_id = _study(engine, placements=["P1/A01"])
    body = _preview(
        client, experiment_id, "plate_key,well,sample_code,od\nP1,A1,S-1,0.2\n", _mapping(catalogue)
    ).json()
    with Session(engine) as db:
        experiment = db.get(Experiment, experiment_id)
        experiment.record_revision += 1
        db.commit()

    assert _commit(client, body).status_code == 412


def test_a_crash_before_publication_returns_the_batch_to_the_queue(screening):
    client, engine, catalogue = screening
    experiment_id = _study(engine, placements=["P1/A01"])
    body = _preview(
        client, experiment_id, "plate_key,well,sample_code,od\nP1,A1,S-1,0.2\n", _mapping(catalogue)
    ).json()
    assert _commit(client, body).status_code == 202

    with Session(engine) as db:
        worker = ScreeningImportWorker(db, worker_id="crashed")
        batch, attempt = worker.claim_next()
        assert batch.state == "running"
        db.execute(
            text(
                "UPDATE screening_import_attempts SET lease_expires_at = now() - interval '1 hour'"
                " WHERE id = :a"
            ),
            {"a": str(attempt.id)},
        )
        db.commit()

    with Session(engine) as db:
        assert ScreeningImportWorker(db, worker_id="reaper").reap_expired_leases() == 1
    assert _counts(engine, experiment_id)["runs"] == 0
    assert _publish(engine).state == "published"
    assert _counts(engine, experiment_id)["runs"] == 1


def test_a_crash_after_publication_recovers_the_manifest_without_appending(screening):
    client, engine, catalogue = screening
    experiment_id = _study(engine, placements=["P1/A01"])
    body = _preview(
        client, experiment_id, "plate_key,well,sample_code,od\nP1,A1,S-1,0.2\n", _mapping(catalogue)
    ).json()
    assert _commit(client, body).status_code == 202
    assert _publish(engine).state == "published"

    assert _publish(engine) is None
    assert _counts(engine, experiment_id)["runs"] == 1
    with Session(engine) as db:
        batch = db.get(ScreeningImportBatch, UUID(body["batch_id"]))
    assert batch.result_manifest["counts"]["runs_created"] == 1


def test_a_service_identity_cannot_preview_a_screening_file(screening):
    client, engine, catalogue = screening
    experiment_id = _study(engine, placements=["P1/A01"])
    service_id = uuid4()
    with Session(engine) as db:
        db.add(
            ServicePrincipal(id=service_id, name="Robot", api_key_hash="x" * 64, is_active=True)
        )
        role_id = db.execute(select(Role.id).where(Role.name == "technician")).scalar_one()
        db.add(
            WorkspaceMembership(
                id=uuid4(),
                workspace_id=WORKSPACE,
                role_id=role_id,
                service_principal_id=service_id,
                is_active=True,
            )
        )
        db.commit()
    service = Principal(
        id=service_id,
        display_name="Robot",
        principal_type="service",
        roles=["technician"],
        credential_type="api_key",
        api_key_hash="x" * 64,
        active_workspace=WorkspaceAccess(
            id=WORKSPACE, slug="development-sandbox", name="Sandbox", role="technician"
        ),
    )
    app.dependency_overrides[require_auth] = lambda: service

    refused = _preview(
        client, experiment_id, "plate_key,well,sample_code,od\nP1,A1,S-1,0.2\n", _mapping(catalogue)
    )
    assert refused.status_code == 403
    assert refused.json()["detail"]["code"] == "screening_human_session_required"


def test_the_routes_are_absent_while_the_capability_is_off(screening, monkeypatch):
    client, engine, catalogue = screening
    experiment_id = _study(engine, placements=["P1/A01"])
    monkeypatch.setenv("FEATURE_SCREENING_ENABLED", "false")

    refused = _preview(
        client, experiment_id, "plate_key,well,sample_code,od\nP1,A1,S-1,0.2\n", _mapping(catalogue)
    )
    assert refused.status_code == 404
    assert refused.json()["detail"]["code"] == "capability_unavailable"


@pytest.mark.parametrize("field, value", [("result_manifest", "'{}'::jsonb"),
                                          ("result_digest", "repeat('a', 64)"),
                                          ("parser_version", "'changed'")])
def test_published_screening_identity_and_results_are_immutable(screening, field, value):
    client, engine, catalogue = screening
    _, body = _admit_two_wells(client, engine, catalogue)
    assert _publish(engine).state == "published"
    with engine.begin() as connection, pytest.raises(Exception, match="published screening evidence is immutable"):
        connection.execute(text(f"UPDATE screening_import_batches SET {field} = {value} WHERE id = :id"),
                           {"id": body["batch_id"]})


def test_screening_recommit_after_attempts_exhausted_has_a_fresh_budget(screening):
    client, engine, catalogue = screening
    experiment_id, body = _admit_two_wells(client, engine, catalogue)
    for number in range(1, 4):
        with Session(engine) as db:
            worker = ScreeningImportWorker(db)
            _, attempt = worker.claim_next()
            assert attempt.attempt_number == number
            db.execute(text("UPDATE screening_import_attempts SET lease_expires_at = clock_timestamp() - interval '1 second' WHERE id = :id"), {"id": attempt.id})
            db.commit()
            assert worker.reap_expired_leases() == 1
    with Session(engine) as db:
        batch = db.get(ScreeningImportBatch, UUID(body["batch_id"]))
        assert batch.failure_code == "attempts_exhausted"
    preview = _preview(client, experiment_id, TWO_WELL_CSV, _mapping(catalogue)).json()
    assert _commit(client, preview, key="fresh-admission").status_code == 202
    assert _publish(engine).state == "published"
    with engine.connect() as connection:
        assert connection.execute(text("SELECT array_agg(attempt_number ORDER BY claimed_at) FROM screening_import_attempts")).scalar_one() == [1, 2, 3, 1]


@pytest.mark.parametrize("source_case", ["foreign_batch", "unrelated_acquisition", "shadowed"])
def test_screening_item_evidence_requires_its_batch_and_source_acquisition(screening, source_case):
    client, engine, catalogue = screening
    experiment_id, run_id = _sample_assay_study(engine, wells=["A01"])
    mapping = _mapping(catalogue, mode="sample_assay:v1")
    first = _preview(client, experiment_id, _assay_csv([("S-1", "A01", "r1", 1)]), mapping).json()
    assert _commit(client, first).status_code == 202
    assert _publish(engine).state == "published"
    second = _preview(client, experiment_id, _assay_csv([("S-1", "A02", "r2", 2)]), mapping).json()
    with Session(engine) as db:
        evidence = db.execute(select(ScreeningImportItem).where(ScreeningImportItem.batch_id == UUID(first["batch_id"]))).scalar_one()
        source_id = evidence.published_data_source_id
        if source_case == "unrelated_acquisition":
            batch = db.get(ScreeningImportBatch, UUID(second["batch_id"]))
            source = DataSource(id=uuid4(), workspace_id=WORKSPACE, run_id=run_id,
                                uploaded_file_id=batch.uploaded_file_id, source_type="screening_import",
                                source_kind="assay", source_metadata={"screening_batch_id": second["batch_id"]})
            db.add(source)
            db.flush()
            source_id = source.id
        item = db.execute(select(ScreeningImportItem).where(ScreeningImportItem.batch_id == UUID(second["batch_id"]))).scalar_one()
        if source_case == "shadowed":
            batch = db.get(ScreeningImportBatch, UUID(second["batch_id"]))
            db.execute(text(
                "CREATE TEMP TABLE data_sources ON COMMIT DROP AS"
                " SELECT * FROM public.data_sources WHERE id = :id"
            ), {"id": source_id})
            db.execute(text(
                "UPDATE pg_temp.data_sources SET uploaded_file_id = :upload,"
                " metadata = jsonb_build_object('screening_batch_id', CAST(:batch AS text))"
            ), {"upload": batch.uploaded_file_id, "batch": second["batch_id"]})
        item.published_run_id = run_id
        item.published_sample_id = evidence.published_sample_id
        item.published_acquisition_id = evidence.published_acquisition_id
        item.published_data_source_id = source_id
        with pytest.raises(Exception, match="screening item evidence belongs to another source or batch"):
            db.flush()
        db.rollback()
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM screening_import_items WHERE batch_id = :id AND published_run_id IS NOT NULL"), {"id": second["batch_id"]}).scalar_one() == 0


def test_screening_database_refuses_a_second_published_sample_replicate(screening, monkeypatch):
    from app.services import screening_imports

    client, engine, catalogue = screening
    experiment_id, _ = _sample_assay_study(engine, wells=["A01"])
    mapping = _mapping(catalogue, mode="sample_assay:v1")
    first = _preview(client, experiment_id, _assay_csv([("S-1", "A01", "r1", 1)]), mapping).json()
    assert _commit(client, first).status_code == 202
    assert _publish(engine).state == "published"
    monkeypatch.setattr(screening_imports, "_replay_problems", lambda *args: [])
    second = _preview(client, experiment_id, _assay_csv([("S-1", "A02", "r1", 2)]), mapping).json()
    assert _commit(client, second, key="duplicate-replicate").status_code == 202
    with pytest.raises(Exception, match="uq_screening_items_published_replicate"):
        _publish(engine)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM screening_import_items WHERE published_sample_id IS NOT NULL")).scalar_one() == 1


def test_screening_publication_checks_the_committer_not_the_previewer(screening):
    client, engine, catalogue = screening
    experiment_id = _study(engine, placements=["P1/A01", "P1/A02"])
    body = _preview(client, experiment_id, TWO_WELL_CSV, _mapping(catalogue)).json()
    user_id, session_id = uuid4(), uuid4()
    with Session(engine) as db:
        db.add(User(id=user_id, email="committer@example.test", display_name="Committer"))
        db.flush()
        role = db.execute(select(Role).where(Role.name == "scientist")).scalar_one()
        db.add(WorkspaceMembership(workspace_id=WORKSPACE, user_id=user_id, role_id=role.id))
        db.add(UserSession(id=session_id, user_id=user_id, current_token_id=uuid4().hex))
        db.commit()
    actor = Principal(id=user_id, display_name="Committer", principal_type="user", roles=["scientist"],
                      credential_type="session", session_id=session_id,
                      credential_expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
                      active_workspace=WorkspaceAccess(id=WORKSPACE, slug="development-sandbox", name="Sandbox", role="scientist"))
    app.dependency_overrides[require_auth] = lambda: actor
    assert _commit(client, body).status_code == 202
    with Session(engine) as db:
        batch = db.get(ScreeningImportBatch, UUID(body["batch_id"]))
        assert (batch.principal_id, batch.session_id) == (user_id, session_id)
        db.get(UserSession, session_id).revoked_at = datetime.now(timezone.utc)
        db.commit()
    assert _publish(engine).failure_code == "authority_revoked"
    assert _counts(engine, experiment_id)["runs"] == 0


def test_screening_rechecks_credential_after_scientific_writes(screening, monkeypatch):
    client, engine, catalogue = screening
    experiment_id, _ = _admit_two_wells(client, engine, catalogue)
    original = screening_publish._publish_culture

    def expire_after_writes(db, batch, *args):
        result = original(db, batch, *args)
        batch.credential_kind = "session"
        batch.session_id = uuid4()
        batch.credential_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        return result

    monkeypatch.setattr(screening_publish, "_publish_culture", expire_after_writes)
    assert _publish(engine).failure_code == "authority_revoked"
    assert _counts(engine, experiment_id)["runs"] == 0


def _reclaim_screening(engine, attempt_id):
    with Session(engine) as db:
        db.execute(text("UPDATE screening_import_attempts SET lease_expires_at = clock_timestamp() - interval '1 second' WHERE id = :id"), {"id": attempt_id})
        db.commit()
        worker = ScreeningImportWorker(db, worker_id="replacement")
        assert worker.reap_expired_leases() == 1
        _, replacement = worker.claim_next()
        return replacement.id, replacement.token


def test_screening_late_refusal_cannot_fail_a_replacement_attempt(screening):
    client, engine, catalogue = screening
    _, body = _admit_two_wells(client, engine, catalogue)
    with Session(engine) as db:
        worker = ScreeningImportWorker(db)
        _, attempt = worker.claim_next()
        attempt_id, token = attempt.id, attempt.token
        db.rollback()
        replacement_id, replacement_token = _reclaim_screening(engine, attempt_id)
        outcome = worker._record_refusal(UUID(body["batch_id"]), attempt_id, token,
                                        screening_publish.ScreeningPublicationError("late_failure", "late"))
        assert outcome.state == "running"
        assert worker.renew_lease(attempt_id, token) is False
        assert worker.renew_lease(replacement_id, replacement_token) is True
    with engine.connect() as connection:
        assert connection.execute(text("SELECT outcome FROM screening_import_attempts WHERE id = :id"), {"id": replacement_id}).scalar_one() is None
        assert connection.execute(text("SELECT failure_code FROM screening_import_batches WHERE id = :id"), {"id": body["batch_id"]}).scalar_one() is None


def test_screening_reclaimed_live_publisher_rolls_back_its_science(screening, monkeypatch):
    client, engine, catalogue = screening
    experiment_id, body = _admit_two_wells(client, engine, catalogue)
    original = screening_publish._publish_culture

    def reclaim_after_writes(db, batch, *args):
        result = original(db, batch, *args)
        attempt_id = db.execute(text("SELECT id FROM screening_import_attempts WHERE batch_id = :id AND released_at IS NULL"), {"id": batch.id}).scalar_one()
        _reclaim_screening(engine, attempt_id)
        return result

    monkeypatch.setattr(screening_publish, "_publish_culture", reclaim_after_writes)
    assert _publish(engine).failure_code == "attempt_fenced"
    assert _counts(engine, experiment_id)["runs"] == 0
    with engine.connect() as connection:
        assert connection.execute(text("SELECT state FROM screening_import_batches WHERE id = :id"), {"id": body["batch_id"]}).scalar_one() == "running"


def test_screening_final_fence_uses_wall_time(screening, monkeypatch):
    client, engine, catalogue = screening
    experiment_id, _ = _admit_two_wells(client, engine, catalogue)
    original = screening_publish._publish_culture

    def expire_after_transaction_start(db, batch, *args):
        result = original(db, batch, *args)
        db.execute(text("UPDATE screening_import_attempts SET lease_expires_at = clock_timestamp() WHERE batch_id = :id AND released_at IS NULL"), {"id": batch.id})
        return result

    monkeypatch.setattr(screening_publish, "_publish_culture", expire_after_transaction_start)
    assert _publish(engine).failure_code == "attempt_fenced"
    assert _counts(engine, experiment_id)["runs"] == 0


def test_screening_worker_renews_a_live_claim_during_publication(screening, monkeypatch):
    import threading
    from app.workers import screening as worker_module

    client, engine, catalogue = screening
    _admit_two_wells(client, engine, catalogue)
    monkeypatch.setattr(worker_module, "HEARTBEAT_SECONDS", 0.01)
    renewed = threading.Event()
    original_renew = ScreeningImportWorker.renew_lease
    original_publish = screening_publish._publish_culture

    def renew(worker, attempt_id, token):
        result = original_renew(worker, attempt_id, token)
        if result:
            renewed.set()
        return result

    def wait_for_renewal(db, batch, *args):
        assert renewed.wait(5)
        with engine.connect() as connection:
            assert connection.execute(text("SELECT heartbeat_at > claimed_at FROM screening_import_attempts WHERE batch_id = :id AND released_at IS NULL"), {"id": batch.id}).scalar_one() is True
        return original_publish(db, batch, *args)

    monkeypatch.setattr(ScreeningImportWorker, "renew_lease", renew)
    monkeypatch.setattr(screening_publish, "_publish_culture", wait_for_renewal)
    assert _publish(engine).state == "published"


def test_screening_concurrent_studies_recheck_replicates_under_the_run_lock(screening, monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from sqlalchemy import event

    client, engine, catalogue = screening
    first_study, run_id = _sample_assay_study(engine, wells=["A01"])
    second_study = _study(engine)
    response = client.post(
        f"/api/experiments/{second_study}/reference-runs",
        json={"run_id": str(run_id), "label": "Reference", "position": 1},
        headers={"Idempotency-Key": "reference-run", "If-Match": client.get(f"/api/experiments/{second_study}").headers["ETag"]},
    )
    assert response.status_code == 200, response.text
    mapping = _mapping(catalogue, mode="sample_assay:v1")
    for study, well in ((first_study, "A01"), (second_study, "A02")):
        body = _preview(client, study, _assay_csv([("S-1", well, "r1", 1)]), mapping).json()
        assert _commit(client, body, key=f"commit-{well}").status_code == 202
    first_resolving, second_locking = threading.Event(), threading.Event()
    original = screening_publish.resolve_targets
    first_thread = []

    def resolve(db, workspace_id, experiment, manifest):
        if experiment.id == first_study:
            first_thread.append(threading.get_ident())
            first_resolving.set()
            assert second_locking.wait(5)
        return original(db, workspace_id, experiment, manifest)

    def observe_lock(connection, cursor, statement, parameters, context, executemany):
        if first_resolving.is_set() and threading.get_ident() != first_thread[0]:
            if "FROM runs" in statement and "FOR UPDATE" in statement:
                second_locking.set()

    monkeypatch.setattr(screening_publish, "resolve_targets", resolve)
    event.listen(engine, "before_cursor_execute", observe_lock)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(_publish, engine)
            assert first_resolving.wait(5)
            second = pool.submit(_publish, engine)
            assert first.result(timeout=10).state == "published"
            assert second.result(timeout=10).failure_code == "targets_changed"
    finally:
        event.remove(engine, "before_cursor_execute", observe_lock)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM assay_results")).scalar_one() == 1


def test_screening_sample_assay_spans_two_target_runs(screening):
    client, engine, catalogue = screening
    experiment_id, first_run = _sample_assay_study(engine, wells=["A01"])
    with Session(engine) as db:
        second_run = Run(id=uuid4(), workspace_id=WORKSPACE, experiment_id=experiment_id,
                         name="Second", status="completed")
        db.add(second_run)
        db.flush()
        db.add(Sample(id=uuid4(), run_id=second_run.id, sample_code="S-2", time_source="manual"))
        db.commit()
        run_ids = {first_run, second_run.id}
    body = _preview(client, experiment_id,
                    _assay_csv([("S-2", "A01", "r1", 2), ("S-1", "A02", "r1", 1)]),
                    _mapping(catalogue, mode="sample_assay:v1")).json()
    assert _commit(client, body).status_code == 202
    assert _publish(engine).state == "published"
    with Session(engine) as db:
        sources = db.execute(select(DataSource)).scalars().all()
        assert {source.run_id for source in sources} == run_ids
        assert len({source.uploaded_file_id for source in sources}) == 1
        assert db.execute(select(Run.data_revision).where(Run.id.in_(run_ids))).scalars().all() == [1, 1]
        assert db.execute(select(AssayResult.value_numeric)).scalars().all() == [2, 1]


@pytest.mark.parametrize("filename", [".", "..", "", None])
def test_screening_directory_and_empty_filenames_are_refused(screening, filename):
    from fastapi import HTTPException
    from app.api.endpoints.screening_imports import _safe_filename

    _, engine, _ = screening
    with pytest.raises(HTTPException) as refused:
        _safe_filename(filename)
    assert refused.value.status_code == 422
    assert refused.value.detail == {"code": "screening_filename_invalid"}
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM scientific_storage_reservations")).scalar_one() == 0


def test_screening_retained_destination_is_a_regular_file_in_its_directory(screening):
    client, engine, catalogue = screening
    experiment_id = _study(engine, placements=["P1/A01", "P1/A02"])
    body = _preview(client, experiment_id, TWO_WELL_CSV, _mapping(catalogue)).json()
    path = _retained_path(engine)
    assert path.is_file() and not path.is_symlink()
    with Session(engine) as db:
        batch = db.get(ScreeningImportBatch, UUID(body["batch_id"]))
        assert path.parent.name == str(batch.uploaded_file_id)


def test_screening_concurrent_first_previews_retain_one_file(screening, tmp_path):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from app.db.database import get_db

    client, engine, catalogue = screening
    _capacity(engine, tmp_path)
    experiment_id = _study(engine, placements=["P1/A01", "P1/A02"])
    ready = threading.Barrier(2)
    backend_ids = []

    def request_session():
        with Session(engine) as db:
            backend_ids.append(db.execute(text("SELECT pg_backend_pid()")).scalar_one())
            ready.wait(timeout=10)
            yield db

    app.dependency_overrides[get_db] = request_session
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(_preview, client, experiment_id, TWO_WELL_CSV, _mapping(catalogue))
                   for _ in range(2)]
        responses = [future.result(timeout=20) for future in futures]
    assert len(set(backend_ids)) == 2
    assert sorted(response.status_code for response in responses) in ([200, 200], [200, 409])
    assert len({response.json()["batch_id"] for response in responses if response.status_code == 200}) == 1
    reservations, reserved, files, batches = _storage_ledger(engine)
    assert (files, batches, reserved) == (1, 1, 0)
    assert reservations == [("upload", "published", len(TWO_WELL_CSV.encode()), 0, WORKSPACE)]
    retained = _retained_path(engine)
    assert retained.read_bytes() == TWO_WELL_CSV.encode()
    paths = {path.resolve() for path in (tmp_path / "screening-imports").rglob("*") if path.is_file()}
    assert paths == {retained.resolve()}


def test_screening_capability_gate_authenticates_first(screening, monkeypatch):
    from fastapi import HTTPException

    client, _, _ = screening
    monkeypatch.setenv("FEATURE_SCREENING_ENABLED", "false")

    def unauthenticated():
        raise HTTPException(401, detail="authentication required")

    app.dependency_overrides[require_auth] = unauthenticated
    response = client.get(f"/api/imports/{uuid4()}")
    assert response.status_code == 401
    assert response.json()["detail"] == "authentication required"


def test_screening_repreview_refreshes_the_manifest_digest(screening):
    client, engine, catalogue = screening
    experiment_id = _study(engine, placements=["P1/A01", "P1/A02"])
    first = _preview(client, experiment_id, TWO_WELL_CSV, _mapping(catalogue)).json()
    with engine.begin() as connection:
        connection.execute(text("UPDATE screening_import_batches SET manifest_digest = repeat('a', 64)"))
    second = _preview(client, experiment_id, TWO_WELL_CSV, _mapping(catalogue)).json()
    with Session(engine) as db:
        batch = db.get(ScreeningImportBatch, UUID(first["batch_id"]))
        assert batch.manifest_digest == second["manifest_digest"]
        assert batch.manifest_digest == first["manifest_digest"]
    assert _commit(client, second).status_code == 202


def test_screening_exhausted_claim_is_distinct_from_an_empty_queue(screening):
    from app.workers.screening import PublicationOutcome

    client, engine, catalogue = screening
    _, body = _admit_two_wells(client, engine, catalogue)
    with Session(engine) as db:
        worker = ScreeningImportWorker(db)
        _, attempt = worker.claim_next()
        with pytest.raises(IntegrityError, match="chk_screening_attempts_number"), db.begin_nested():
            db.execute(text("UPDATE screening_import_attempts SET attempt_number = 4 WHERE id = :id"), {"id": attempt.id})
        db.execute(text("UPDATE screening_import_attempts SET attempt_number = 3, released_at = clock_timestamp(), outcome = 'reclaimed' WHERE id = :id"), {"id": attempt.id})
        db.execute(text("UPDATE screening_import_batches SET state = 'queued' WHERE id = :id"), {"id": body["batch_id"]})
        db.commit()
        outcome = worker.run_once()
        assert outcome == PublicationOutcome(UUID(body["batch_id"]), "failed", "attempts_exhausted")
        assert worker.run_once() is None


def test_screening_two_workers_publish_one_queued_batch_once(screening):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    client, engine, catalogue = screening
    experiment_id, _ = _admit_two_wells(client, engine, catalogue)
    ready = threading.Barrier(2)

    def publish():
        ready.wait(timeout=5)
        return _publish(engine)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(publish) for _ in range(2)]
        outcomes = [future.result(timeout=10) for future in futures]
    assert sum(outcome is None for outcome in outcomes) == 1
    assert [outcome.state for outcome in outcomes if outcome is not None] == ["published"]
    assert _counts(engine, experiment_id)["runs"] == 2
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM screening_import_attempts")).scalar_one() == 1


def test_published_screening_item_evidence_is_immutable(screening):
    client, engine, catalogue = screening
    _, body = _admit_two_wells(client, engine, catalogue)
    assert _publish(engine).state == "published"
    with engine.begin() as connection, pytest.raises(
        Exception, match="published screening evidence is immutable"
    ):
        connection.execute(
            text("UPDATE screening_import_items SET original_cells = '{}'::jsonb WHERE batch_id = :id"),
            {"id": body["batch_id"]},
        )


@pytest.mark.parametrize("field", ["uploaded_file_id", "screening_batch_id"])
def test_screening_source_identity_is_pinned_but_other_metadata_remains_mutable(screening, field):
    client, engine, catalogue = screening
    _, published = _admit_two_wells(client, engine, catalogue)
    assert _publish(engine).state == "published"
    other_study = _study(engine, placements=["P1/A01", "P1/A02"])
    other = _preview(client, other_study, TWO_WELL_CSV, _mapping(catalogue)).json()
    with Session(engine) as db:
        item = db.execute(select(ScreeningImportItem).where(
            ScreeningImportItem.batch_id == UUID(published["batch_id"])
        ).order_by(ScreeningImportItem.source_row_number)).scalars().first()
        source_id = item.published_data_source_id
        other_upload = db.get(ScreeningImportBatch, UUID(other["batch_id"])).uploaded_file_id
    assignment = (
        "uploaded_file_id = :value" if field == "uploaded_file_id" else
        "metadata = jsonb_set(metadata, '{screening_batch_id}', to_jsonb(CAST(:value AS text)))"
    )
    with pytest.raises(IntegrityError, match="published screening source identity is immutable"), engine.begin() as connection:
        connection.execute(text(f"UPDATE public.data_sources SET {assignment} WHERE id = :id"),
                           {"id": source_id, "value": other_upload if field == "uploaded_file_id" else other["batch_id"]})
    with engine.begin() as connection:
        metadata = connection.execute(text(
            "UPDATE public.data_sources SET metadata = metadata || '{\"operator_note\": \"reviewed\"}'::jsonb"
            " WHERE id = :id RETURNING metadata"
        ), {"id": source_id}).scalar_one()
    assert metadata["operator_note"] == "reviewed"
    assert metadata["screening_batch_id"] == published["batch_id"]


@pytest.mark.parametrize("table", ["screening_import_batches", "screening_import_items"])
def test_published_screening_evidence_cannot_be_deleted(screening, table):
    client, engine, catalogue = screening
    _, body = _admit_two_wells(client, engine, catalogue)
    assert _publish(engine).state == "published"
    key = "id" if table == "screening_import_batches" else "batch_id"
    with pytest.raises(IntegrityError, match="published screening evidence is immutable"), engine.begin() as connection:
        connection.execute(text(f"DELETE FROM public.{table} WHERE {key} = :id"),
                           {"id": body["batch_id"]})
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM public.screening_import_batches")).scalar_one() == 1
        assert connection.execute(text("SELECT count(*) FROM public.screening_import_items")).scalar_one() == 2


def test_previewed_screening_batch_and_items_can_still_be_deleted(screening):
    client, engine, catalogue = screening
    experiment_id = _study(engine, placements=["P1/A01", "P1/A02"])
    body = _preview(client, experiment_id, TWO_WELL_CSV, _mapping(catalogue)).json()
    with engine.begin() as connection:
        assert connection.execute(text("SELECT count(*) FROM public.screening_import_items")).scalar_one() == 2
        assert connection.execute(text("DELETE FROM public.screening_import_batches WHERE id = :id"),
                                  {"id": body["batch_id"]}).rowcount == 1
        assert connection.execute(text("SELECT count(*) FROM public.screening_import_batches")).scalar_one() == 0
        assert connection.execute(text("SELECT count(*) FROM public.screening_import_items")).scalar_one() == 0
