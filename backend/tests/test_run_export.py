"""Tests for the streamed run export bundle service."""

import csv
import hashlib
import io
import json
import tempfile
import zipfile
from datetime import timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.db.database import ScientificReadUnavailable
from app.db.seeds.runner import seed_development
from app.models.domain import (
    AssayResult,
    AuditLog,
    CurationAction,
    Measurement,
    MeasurementType,
    ProcessPhase,
    RunEvent,
    Sample,
)
from app.services import run_export
from app.services.run_export import (
    AUDIT_REQUIRES_ADMIN,
    BUNDLE_COMPONENTS,
    CHUNK_SIZE,
    NOT_REQUESTED,
    bundle_filename,
    iter_run_bundle,
    parse_bundle_components,
)
from app.services.run_export_sources import (
    MISSING_SOURCE_FILE,
    NO_DURABLE_UPLOAD,
    NO_SOURCE_PATH,
    UNSAFE_SOURCE_PATH,
)
from app.services.upload_storage import resolve_upload_path
from tests.run_export_fixtures import NOW, FakeExportDB, _channel, export_run, use_channel_doubles
from tests.scientific_query_fixtures import _seed_runs
from tests.scientific_read_fixtures import establish_scientific_read_fixture
from tests.test_unavailable_observations import (
    UNAVAILABLE_SENTINEL,
    _csv,
    _ingest,
    nan_producer,  # noqa: F401 - pytest fixture
)
from tests.unit_resolution_support import ingest_auth as ingest_auth
from tests.unit_resolution_support import keyed, seen_channel


@pytest.fixture(autouse=True)
def _catalog_fingerprint(monkeypatch, request):
    """Keep bundle tests focused on exported component contents."""
    for module in (
        "app.services.run_export",
        "app.services.run_detail",
        "app.services.series_queries",
    ):
        monkeypatch.setattr(f"{module}.scientific_catalog_fingerprint", lambda db: "a" * 64)
    if request.node.get_closest_marker("integration") is None:
        monkeypatch.setattr("app.services.run_export.unit_evidence_fingerprints", lambda db: {})
    if request.node.get_closest_marker("integration") is None:
        use_channel_doubles(monkeypatch)


def _bundle(principal_factory, db, run, include, actor=None):
    chunks = list(iter_run_bundle(db, actor or principal_factory("admin"), run, include))
    archive = zipfile.ZipFile(io.BytesIO(b"".join(chunks)))
    assert archive.testzip() is None
    return chunks, archive


def _manifest(archive):
    return json.loads(archive.read("manifest.json"))


@pytest.mark.core
def test_default_bundle_carries_every_component(principal_factory):
    run = export_run()
    db = FakeExportDB(
        channels=[_channel([0.0, 1.0])],
        metric_versions=[("od600", 3)],
        assays=[
            (
                SimpleNamespace(
                    id=uuid4(),
                    acquisition_id=None,
                    observation_origin=None,
                    canonical_value_numeric=None,
                    value_numeric=4.2,
                    censoring=None,
                    value_text=None,
                    quality="good",
                    method="HPLC",
                    dilution_factor=2.0,
                ),
                Sample(
                    sample_code="S-001",
                    sample_time_hours=12.0,
                    sample_ts_utc=NOW,
                    volume_ml=60,
                    withdrawal_kind="partial_harvest",
                    kind_origin={"kind": "person", "actor": "Scientist", "at": NOW.isoformat()},
                ),
                SimpleNamespace(code="glucose", name="Glucose"),
                SimpleNamespace(symbol="g/L"),
                None,
                None,
                "acquisition_unresolved",
            )
        ],
        events=[
            SimpleNamespace(
                id=uuid4(),
                event_type="induction",
                event_kind="induction",
                kind_origin={
                    "kind": "default_rule",
                    "rule_id": "event_kind_from_label",
                    "version": 1,
                    "source_label": "induction",
                },
                trigger={"kind": "time"},
                event_ts_utc=NOW,
                event_ts_raw="2026-08-16 09:00",
                time_source="manual",
                timezone="UTC",
                description="IPTG added",
                created_at=NOW,
                created_by="operator",
            )
        ],
        phases=[
            SimpleNamespace(
                id=uuid4(),
                phase_type="feed",
                start_event_id=None,
                end_event_id=None,
                start_ts_utc=NOW,
                end_ts_utc=None,
                start_time_hours=12.0,
                end_time_hours=36.0,
                description=None,
            )
        ],
        curation_actions=[
            SimpleNamespace(
                id=uuid4(),
                action_type="mark_invalid",
                status="applied",
                actor="scientist",
                reason="sensor drift",
                note=None,
                target_identity=None,
                selection_query=None,
                before_state={"quality": "good"},
                after_state={"quality": "bad"},
                audit_target_metadata={"run_ids": [str(run.id)]},
                reversed_action_id=None,
                reversed_by_action_id=None,
                created_at=NOW,
                updated_at=NOW,
            )
        ],
        audit_logs=[
            SimpleNamespace(
                id=7,
                event_time=NOW,
                actor="operator",
                action="create",
                target_type="run",
                target_id=str(run.id),
                before_json=None,
                after_json={"run_id": str(run.id)},
                request_id="req-1",
                ip_address="127.0.0.1",
                user_agent="pytest",
                workspace_id=run.workspace_id,
            )
        ],
        data_source_uploads=[],
    )

    _, archive = _bundle(principal_factory, db, run, set(BUNDLE_COMPONENTS))

    assert set(archive.namelist()) == {
        "manifest.json",
        "run.json",
        "curation_actions.json",
        "timeseries.csv",
        "assays.csv",
        "events.csv",
        "phases.csv",
        "audit.jsonl",
    }
    assert json.loads(archive.read("run.json"))["name"] == "Fed-batch #7"
    assert json.loads(archive.read("curation_actions.json"))[0]["action_type"] == "mark_invalid"
    assert json.loads(archive.read("audit.jsonl").splitlines()[0])["id"] == 7
    assay = next(csv.DictReader(io.StringIO(archive.read("assays.csv").decode())))
    assert assay["sample_code"] == "S-001"
    assert (assay["sample_volume_ml"], assay["withdrawal_kind"]) == ("60", "partial_harvest")
    assert json.loads(assay["kind_origin"])["actor"] == "Scientist"
    assert assay["value"] == ""
    assert (assay["reported_unit"], assay["reported_value"]) == ("g/L", "4.2")
    assert assay["ineligibility_reason"] == "acquisition_unresolved"
    event = next(csv.DictReader(io.StringIO(archive.read("events.csv").decode())))
    assert (event["event_type"], event["event_kind"], event["event_ts_utc"]) == (
        "induction",
        "induction",
        "2026-08-16 09:00:00+00:00",
    )
    assert json.loads(event["kind_origin"])["rule_id"] == "event_kind_from_label"
    assert json.loads(event["trigger"]) == {"kind": "time"}
    assert "feed" in archive.read("phases.csv").decode()
    manifest = _manifest(archive)
    assert manifest["run"]["id"] == str(run.id)
    assert manifest["metric_versions"] == [{"metric_code": "od600", "metric_version": 3}]
    assert manifest["components"]["timeseries"] == {
        "included": True,
        "members": ["timeseries.csv"],
    }


def test_include_selects_components_and_manifest_records_omissions(principal_factory):
    run = export_run()
    db = FakeExportDB(channels=[_channel([0.0])], metric_versions=[("od600", 1)])

    _, archive = _bundle(principal_factory, db, run, {"timeseries"})

    assert set(archive.namelist()) == {"manifest.json", "timeseries.csv"}
    components = _manifest(archive)["components"]
    assert components["assays"] == {"included": False, "reason": NOT_REQUESTED}
    assert components["metadata"] == {"included": False, "reason": NOT_REQUESTED}


def test_timeseries_keeps_every_measurement_at_full_resolution(principal_factory):
    run = export_run()
    db = FakeExportDB(
        channels=[_channel([index * 0.01 for index in range(2500)], range(2500))],
        metric_versions=[("od600", 1)],
    )

    _, archive = _bundle(principal_factory, db, run, {"timeseries"})

    lines = archive.read("timeseries.csv").decode().splitlines()
    assert len(lines) == 2500 + 1
    assert lines[0] == (
        "time_hours,variable_code,variable_display_name,unit,value,quality,"
        "acquisition_id,series_id,series_descriptor,observation_origin,ineligibility_reason,reading_notes"
    )


def _run_event_session(run_id, event_ids):
    engine = create_engine("sqlite://")
    db = Session(engine)
    db.execute(
        text(
            "CREATE TABLE run_events (id CHAR(32), run_id CHAR(32), event_type VARCHAR(50), "
            "event_ts_utc TIMESTAMP, event_ts_raw VARCHAR(100), time_source VARCHAR(20), "
            "timezone VARCHAR(64), description TEXT, metadata TEXT, created_at TIMESTAMP, "
            "created_by VARCHAR(255), event_kind TEXT, kind_origin TEXT, trigger TEXT)"
        )
    )
    db.execute(
        text("INSERT INTO run_events (id, run_id, event_type) VALUES (:id, :run_id, 'feed')"),
        [{"id": event_id.hex, "run_id": run_id.hex} for event_id in event_ids],
    )
    return engine, db


def test_keyset_pages_carry_every_row_once_in_identity_order(monkeypatch):
    monkeypatch.setattr(run_export, "ROW_BATCH", 2)
    run = export_run()
    event_ids = [UUID(int=index) for index in (5, 1, 4, 2, 3)]
    engine, db = _run_event_session(run.id, event_ids)

    try:
        with db:
            entities = [row.id for row in run_export._keyset_rows(db.query(RunEvent), RunEvent.id)]
            tuples = run_export._keyset_rows(db.query(RunEvent, RunEvent.event_type), RunEvent.id)

            assert entities == sorted(event_ids)
            assert [row[0].id for row in tuples] == sorted(event_ids)
    finally:
        engine.dispose()


@pytest.mark.integration
@pytest.mark.parametrize(
    "member", ["events.csv", "phases.csv", "curation_actions.json", "audit.jsonl"]
)
def test_bundle_rows_are_chronological_across_pages(
    member, guarded_database, principal_factory, monkeypatch
):
    monkeypatch.setattr(run_export, "ROW_BATCH", 2)
    monkeypatch.setenv("ENV", "development")
    engine = create_engine(guarded_database.database_url)
    with Session(engine) as db:
        seed_development(db)
        run = _seed_runs(db, None, [], count=1, points=0)[0]
        expected = []
        for index in range(6 if member == "events.csv" else 3):
            moment = NOW + timedelta(hours=index)
            fields = {"id": UUID(int=100 - index), "created_at": moment}
            if member == "events.csv":
                row = RunEvent(
                    **fields,
                    run_id=run.id,
                    event_type="feed",
                    event_ts_utc=None if index < 3 else moment,
                )
            elif member == "phases.csv":
                row = ProcessPhase(
                    **fields,
                    run_id=run.id,
                    phase_type="feed",
                    start_time_hours=float(index),
                    start_ts_utc=moment,
                )
            elif member == "curation_actions.json":
                row = CurationAction(
                    **fields,
                    workspace_id=run.workspace_id,
                    action_type="mark_invalid",
                    actor="tester",
                    reason="test",
                    audit_target_metadata={"run_ids": [str(run.id)]},
                )
            else:
                row = AuditLog(
                    event_time=NOW - timedelta(hours=index),
                    actor="tester",
                    action="create",
                    target_type="run",
                    target_id=str(run.id),
                    workspace_id=run.workspace_id,
                )
            db.add(row)
            db.flush()
            expected.append(str(row.id))
        if member == "audit.jsonl":
            expected.reverse()
        actor = principal_factory("admin", workspace_id=run.workspace_id)
        include = {"metadata" if member == "curation_actions.json" else member.split(".")[0]}
        _, archive = _bundle(principal_factory, db, run, include, actor)
        content = archive.read(member).decode()
        if member.endswith(".csv"):
            rows = list(csv.DictReader(io.StringIO(content)))
        elif member.endswith(".json"):
            rows = json.loads(content)
        else:
            rows = [json.loads(line) for line in content.splitlines()]
        assert [str(row["id"]) for row in rows] == expected
    engine.dispose()


@pytest.mark.integration
def test_series_members_are_grouped_and_chronological_across_pages(
    guarded_database, principal_factory, monkeypatch
):
    monkeypatch.setattr(run_export, "ROW_BATCH", 2)
    monkeypatch.setenv("ENV", "development")
    engine = create_engine(guarded_database.database_url)
    with Session(engine) as db:
        seed_development(db)
        run = _seed_runs(db, None, [], count=1, points=0)[0]
        metrics = {
            metric.code: metric
            for metric in db.query(MeasurementType).filter(
                MeasurementType.code.in_(["do", "ph", "glucose", "product"])
            )
        }
        series = [("do", 0.0), ("do", 1.0), ("ph", 0.0), ("ph", 1.0), ("ph", 2.0)]
        for index, (code, hours) in enumerate(series):
            db.add(
                Measurement(
                    id=UUID(int=100 - index),
                    workspace_id=run.workspace_id,
                    run_id=run.id,
                    measurement_type_id=metrics[code].id,
                    measurement_type_version=1,
                    unit_id=metrics[code].default_unit_id,
                    time_hours=hours,
                    ts_utc=NOW + timedelta(hours=hours),
                    value_numeric=1.0,
                    quality="good",
                )
            )
        db.flush()
        establish_scientific_read_fixture(db, run_ids=[run.id])
        assays = [
            ("S3", None, "glucose"),
            ("S1", 1.0, "glucose"),
            ("S2", 1.0, "glucose"),
            ("S2", 1.0, "product"),
            ("S0", 4.0, "glucose"),
        ]
        samples = {}
        for index, (sample_code, hours, code) in enumerate(assays):
            if sample_code not in samples:
                samples[sample_code] = Sample(
                    id=UUID(int=200 - index),
                    run_id=run.id,
                    sample_code=sample_code,
                    sample_time_hours=hours,
                )
                db.add(samples[sample_code])
                db.flush()
            db.add(
                AssayResult(
                    id=UUID(int=300 - index),
                    sample_id=samples[sample_code].id,
                    run_id=run.id,
                    measurement_type_id=metrics[code].id,
                    measurement_type_version=1,
                    value_numeric=1.0,
                )
            )
        db.flush()
        actor = principal_factory("admin", workspace_id=run.workspace_id)
        _, archive = _bundle(principal_factory, db, run, {"timeseries", "assays"}, actor)
        timeseries = csv.DictReader(io.StringIO(archive.read("timeseries.csv").decode()))
        assay_rows = csv.DictReader(io.StringIO(archive.read("assays.csv").decode()))

        assert [(row["variable_code"], row["time_hours"]) for row in timeseries] == [
            ("do", "0.0"),
            ("do", "1.0"),
            ("ph", "0.0"),
            ("ph", "1.0"),
            ("ph", "2.0"),
        ]
        assert [
            (row["sample_code"], row["sample_time_hours"], row["metric_code"]) for row in assay_rows
        ] == [
            ("S3", "", "glucose"),
            ("S1", "1.0", "glucose"),
            ("S2", "1.0", "glucose"),
            ("S2", "1.0", "product"),
            ("S0", "4.0", "glucose"),
        ]
    engine.dispose()


@pytest.mark.integration
@pytest.mark.usefixtures("nan_producer")
def test_timeseries_carries_curated_and_unavailable_points(client, monkeypatch, ingest_auth):
    accepted = _ingest(
        client, ingest_auth, _csv([(0, 0.1), (1, UNAVAILABLE_SENTINEL), (2, 0.3), (3, 0.4)])
    )
    run_id = UUID(accepted["run_id"])
    points = [
        {
            "data_source_id": accepted["data_source_id"],
            "column_name": "Glucose (g/L)",
            "row_index": row_index,
        }
        for row_index in range(4)
    ]
    invalid = client.post(
        "/api/curation/measurements/mark-invalid",
        json={"points": [points[2]], "reason": "Probe fault"},
        headers=keyed({"Authorization": ingest_auth}),
    )
    assert invalid.status_code == 200, invalid.text
    edited = client.post(
        "/api/curation/measurements/edit-value",
        json={
            "point": points[3],
            **seen_channel(accepted["data_source_id"], "Glucose (g/L)"),
            "value_numeric": 0.45,
            "reason": "Transcription",
        },
        headers=keyed({"Authorization": ingest_auth}),
    )
    assert edited.status_code == 200, edited.text

    exported = client.get(
        f"/api/runs/{run_id}/export?include=timeseries", headers={"Authorization": ingest_auth}
    )

    assert exported.status_code == 200, exported.text
    archive = zipfile.ZipFile(io.BytesIO(exported.content))
    rows = csv.DictReader(io.StringIO(archive.read("timeseries.csv").decode()))
    assert [
        (row["time_hours"], row["value"], row["quality"], row["ineligibility_reason"])
        for row in rows
    ] == [
        ("0.0", "0.1", "good", ""),
        ("1.0", "nan", "good", ""),
        ("2.0", "0.3", "bad", ""),
        ("3.0", "0.45", "good", ""),
    ]


def test_timeseries_withholds_an_unavailable_value_when_the_unit_is_ineligible(principal_factory):
    db = FakeExportDB(
        channels=[
            _channel([0.0], [float("nan")], quality="suspect"),
            _channel([1.0], [float("nan")], reason="unit_evidence_unreviewed", quality="suspect"),
        ],
        metric_versions=[("od600", 1)],
    )

    _, archive = _bundle(principal_factory, db, export_run(), {"timeseries"})

    rows = csv.DictReader(io.StringIO(archive.read("timeseries.csv").decode()))
    assert [
        (row["time_hours"], row["value"], row["quality"], row["ineligibility_reason"])
        for row in rows
    ] == [
        ("0.0", "nan", "suspect", ""),
        ("1.0", "", "suspect", "unit_evidence_unreviewed"),
    ]


def test_timeseries_neutralises_formula_cells_without_touching_numbers(principal_factory):
    run = export_run()
    db = FakeExportDB(
        channels=[
            _channel([-1.5], [-2.5], code="=cmd|' /C calc'!A0"),
            _channel([0.5], [-0.25], display="@SUM(A1)"),
        ],
        metric_versions=[("=cmd|' /C calc'!A0", 1), ("od600", 1)],
    )

    _, archive = _bundle(principal_factory, db, run, {"timeseries"})

    rows = archive.read("timeseries.csv").decode().splitlines()[1:]
    assert rows[0].startswith("-1.5,'=cmd|' /C calc'!A0,OD 600,AU,-2.5,good,")
    assert rows[1].startswith("0.5,od600,'@SUM(A1),AU,-0.25,good,")


def _data_source(source_type="csv_upload"):
    return SimpleNamespace(
        id=uuid4(),
        source_type=source_type,
        created_at=NOW,
        checksum=None,
        source_profile_revision_id=None,
    )


def _upload(filename, file_path):
    return SimpleNamespace(id=uuid4(), filename=filename, file_path=file_path, created_at=NOW)


def _stored(relative_path, payload=b"time,od600\n0,0.1\n"):

    path = resolve_upload_path(relative_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return path


@pytest.mark.parametrize("checksum", [None, ""])
def test_sources_carry_stored_files_and_name_them_in_the_manifest(principal_factory, checksum):
    data_source_id = str(uuid4())
    stored = _stored(f"{data_source_id}/run.csv")
    run = export_run()
    data_source = _data_source()
    data_source.checksum = checksum
    db = FakeExportDB(
        data_source_uploads=[
            (data_source, _upload("run.csv", f"{data_source_id}/run.csv")),
        ]
    )

    _, archive = _bundle(principal_factory, db, run, {"sources"})

    assert archive.read("sources/run.csv") == stored.read_bytes()
    assert _manifest(archive)["components"]["sources"] == {
        "included": True,
        "members": [
            {
                "member": "sources/run.csv",
                "filename": "run.csv",
                "data_source_id": str(data_source.id),
                "sheet": None,
                "source_profile": None,
                "checksum_sha256": None,
                "integrity": "unverified_source",
            }
        ],
        "omitted": [],
    }


@pytest.mark.parametrize(
    ("upload", "reason"),
    [
        (_upload("gone.csv", f"{uuid4()}/gone.csv"), MISSING_SOURCE_FILE),
        (_upload("nopath.csv", None), NO_SOURCE_PATH),
        (_upload("escape.csv", "../../etc/passwd"), UNSAFE_SOURCE_PATH),
        (_upload("absolute.csv", "/missing/absolute.csv"), UNSAFE_SOURCE_PATH),
        (None, NO_DURABLE_UPLOAD),
    ],
)
def test_sources_report_each_reason_a_file_cannot_travel(upload, reason, principal_factory):
    run = export_run()
    data_source = _data_source()
    db = FakeExportDB(data_source_uploads=[(data_source, upload)])

    _, archive = _bundle(principal_factory, db, run, {"sources"})

    entry = _manifest(archive)["components"]["sources"]
    assert entry["members"] == []
    assert entry["omitted"] == [
        {
            "filename": upload.filename if upload is not None else "",
            "data_source_id": str(data_source.id),
            "sheet": None,
            "source_profile": None,
            "source_type": "csv_upload",
            "reason": reason,
        }
    ]


def test_same_named_uploads_stay_distinct_and_traceable(principal_factory):
    first_id, second_id = str(uuid4()), str(uuid4())
    _stored(f"{first_id}/run.csv", b"first\n")
    _stored(f"{second_id}/run.csv", b"second\n")
    run = export_run()
    db = FakeExportDB(
        data_source_uploads=[
            (_data_source(), _upload("run.csv", f"{first_id}/run.csv")),
            (_data_source(), _upload("run.csv", f"{second_id}/run.csv")),
        ]
    )

    _, archive = _bundle(principal_factory, db, run, {"sources"})

    assert archive.read("sources/run.csv") == b"first\n"
    assert archive.read("sources/run-2.csv") == b"second\n"
    members = _manifest(archive)["components"]["sources"]["members"]
    assert [entry["filename"] for entry in members] == ["run.csv", "run.csv"]


def test_source_member_names_cannot_escape_the_sources_directory(principal_factory):
    data_source_id = str(uuid4())
    _stored(f"{data_source_id}/evil.csv")
    run = export_run()
    db = FakeExportDB(
        data_source_uploads=[
            (_data_source(), _upload("..\\..\\evil.csv", f"{data_source_id}/evil.csv")),
        ]
    )

    _, archive = _bundle(principal_factory, db, run, {"sources"})

    member = archive.namelist()[-1]
    assert member == "sources/.._.._evil.csv"
    tail = member.removeprefix("sources/")
    assert "/" not in tail and "\\" not in tail


def test_large_run_streams_lazily_within_a_bounded_buffer(principal_factory, monkeypatch):
    monkeypatch.setattr(run_export, "BUNDLE_PREPARATION_SECONDS", 3600)
    fetched: list[str] = []
    use_channel_doubles(monkeypatch, fetched)
    codes = [f"metric_{index:02d}" for index in range(30)]
    points = 1000
    total_rows = len(codes) * points
    times = [index * 0.001 for index in range(points)]
    run = export_run()
    db = FakeExportDB(
        channels=[_channel(times, [time * 1.5 for time in times], code=code) for code in codes],
        metric_versions=[(code, 1) for code in codes],
    )

    stream = iter_run_bundle(db, principal_factory("admin"), run, {"timeseries"})
    first = next(stream)
    metrics_before_first_chunk = len(fetched)
    chunks = [first, *stream]

    assert metrics_before_first_chunk < len(codes) * 0.75
    assert fetched == codes
    assert len(chunks) > 1
    assert max(len(chunk) for chunk in chunks) < CHUNK_SIZE * 2
    archive = zipfile.ZipFile(io.BytesIO(b"".join(chunks)))
    assert archive.testzip() is None
    assert len(archive.read("timeseries.csv").decode().splitlines()) == total_rows + 1


def test_archive_members_use_data_descriptors(principal_factory):
    run = export_run()
    db = FakeExportDB(channels=[_channel([0.0])], metric_versions=[("od600", 1)])

    _, archive = _bundle(principal_factory, db, run, {"timeseries"})

    # 0x08 is set only when zipfile could not seek back to patch the local header.
    assert archive.getinfo("timeseries.csv").flag_bits & 0x08


@pytest.mark.parametrize("component", BUNDLE_COMPONENTS)
def test_manifest_only_claims_members_the_archive_holds(component, principal_factory):
    run = export_run()
    db = FakeExportDB(
        channels=[_channel([0.0])],
        metric_versions=[("od600", 1)],
        assays=[],
        events=[],
        phases=[],
        curation_actions=[],
        audit_logs=[],
        data_source_uploads=[],
    )

    _, archive = _bundle(principal_factory, db, run, {component})

    entry = _manifest(archive)["components"][component]
    claimed = [
        member["member"] if isinstance(member, dict) else member for member in entry["members"]
    ]
    assert entry["included"] is True
    assert set(archive.namelist()) == {"manifest.json", *claimed}


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        ("viewer", False),
        ("technician", False),
        ("scientist", False),
        ("admin", True),
        (None, False),
    ],
)
def test_audit_member_travels_only_for_a_workspace_admin(role, expected, principal_factory):
    run = export_run()
    db = FakeExportDB(audit_logs=[])

    _, archive = _bundle(principal_factory, db, run, {"audit"}, actor=principal_factory(role))

    assert ("audit.jsonl" in archive.namelist()) is expected
    if not expected:
        assert _manifest(archive)["components"]["audit"] == {
            "included": False,
            "reason": AUDIT_REQUIRES_ADMIN,
        }


def test_manifest_states_its_format_and_escaping_rule(principal_factory):
    """#477 parses this header, so its shape is part of the contract."""
    run = export_run()
    db = FakeExportDB(channels=[], metric_versions=[])

    _, archive = _bundle(principal_factory, db, run, {"timeseries"})

    manifest = _manifest(archive)
    assert manifest["bundle_format_version"] == 3
    assert manifest["csv_formula_escaping"] == {
        "prefix": "'",
        "triggers": ["\t", "\r", "+", "-", "=", "@"],
        "leading_spaces_ignored": True,
        "plain_numbers_exempt": True,
    }


def test_legacy_assays_export_without_curated_identity_or_unit(principal_factory):
    run = export_run()
    db = FakeExportDB(
        assays=[
            (
                SimpleNamespace(
                    id=uuid4(),
                    acquisition_id=None,
                    observation_origin=None,
                    canonical_value_numeric=None,
                    value_numeric=None,
                    censoring=None,
                    value_text="trace",
                    quality="good",
                    method=None,
                    dilution_factor=None,
                ),
                Sample(
                    sample_code="S-001",
                    withdrawal_kind="analytical_sample",
                    kind_origin={
                        "kind": "default_rule",
                        "rule_id": "withdrawal_kind_default",
                        "version": 1,
                    },
                ),
                SimpleNamespace(code="glucose", name="Glucose"),
                None,
                None,
                None,
                "acquisition_unresolved",
            )
        ],
    )

    _, archive = _bundle(principal_factory, db, run, {"assays"})

    assay = next(csv.DictReader(io.StringIO(archive.read("assays.csv").decode())))
    assert assay["value"] == "" and assay["reported_value"] == "trace"


def test_bundle_filename_slugs_the_run_name():
    run = export_run(name="Fed-batch #7 / pilot")

    assert bundle_filename(run) == f"fed-batch-7-pilot-{str(run.id)[:8]}.zip"
    assert bundle_filename(export_run(name="!!!")).startswith("run-")


@pytest.mark.parametrize("include", ["timeseries,nope", "", "TIMESERIES", "timeseries,,assays"])
def test_parse_bundle_components_rejects_unknown_components(include):
    with pytest.raises(ValueError, match="unknown export components"):
        parse_bundle_components(include)


def test_parse_bundle_components_accepts_known_components():
    assert parse_bundle_components(" timeseries , audit ") == {"timeseries", "audit"}


@pytest.mark.parametrize("failure", ["size", "deadline", "checksum"])
def test_prepared_bundle_failure_removes_private_artifact(
    tmp_path, monkeypatch, failure, principal_factory
):

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    data_source_id = str(uuid4())
    payload = b"a" * 8192
    _stored(f"{data_source_id}/run.csv", payload)
    source = _data_source()
    source.checksum = hashlib.sha256(payload).hexdigest()
    if failure == "size":
        monkeypatch.setattr(run_export, "BUNDLE_MAX_BYTES", 4096)
        error = run_export.BundleTooLarge
    elif failure == "deadline":
        monkeypatch.setattr(run_export, "BUNDLE_PREPARATION_SECONDS", 0)
        error = ScientificReadUnavailable
    else:
        source.checksum = "0" * 64
        error = run_export.SourceChecksumMismatch
    db = FakeExportDB(
        data_source_uploads=[(source, _upload("run.csv", f"{data_source_id}/run.csv"))]
    )
    with pytest.raises(error):
        run_export.prepare_run_bundle(
            db, principal_factory("admin"), export_run(), frozenset({"sources"})
        )
    assert list(tmp_path.glob("fermplot-run-*.zip")) == []


def test_source_checksum_is_verified_from_copied_bytes(principal_factory):

    data_source_id = str(uuid4())
    payload = b"time,probe\n0,1\n"
    _stored(f"{data_source_id}/run.csv", payload)
    source = _data_source()
    source.checksum = hashlib.sha256(payload).hexdigest()
    db = FakeExportDB(
        data_source_uploads=[(source, _upload("run.csv", f"{data_source_id}/run.csv"))]
    )
    _, archive = _bundle(principal_factory, db, export_run(), {"sources"})
    member = _manifest(archive)["components"]["sources"]["members"][0]
    assert member["integrity"] == "verified_sha256"
    assert member["checksum_sha256"] == hashlib.sha256(archive.read(member["member"])).hexdigest()
