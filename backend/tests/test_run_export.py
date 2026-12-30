"""Tests for the streamed run export bundle service."""

import csv
import io
import json
import sys
import zipfile
from datetime import datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.seeds.runner import seed_development
from app.models.domain import (
    AssayResult,
    AuditLog,
    CurationAction,
    MeasurementType,
    ProcessPhase,
    Run,
    RunEvent,
    Sample,
)
from app.portable.fermplot.workspace_bundle import verify_workspace_bundle
from app.services import run_export, run_export_timeseries
from app.services.run_export import (
    AUDIT_REQUIRES_ADMIN,
    BUNDLE_COMPONENTS,
    CHUNK_SIZE,
    NOT_REQUESTED,
    bundle_filename,
    iter_run_bundle,
    parse_bundle_components,
)
from app.services.workspace_export import prepare_workspace_bundle
from tests.run_export_fixtures import NOW, _archive, _manifest
from tests.run_export_fixtures import export_run as export_run
from tests.scientific_query_fixtures import _seed_runs
from tests.scientific_read_fixtures import (
    FixtureReading,
    establish_scientific_read_fixture,
)
from tests.test_unavailable_observations import (
    UNAVAILABLE_SENTINEL,
    _csv,
    _ingest,
    nan_producer,  # noqa: F401 - pytest fixture
)
from tests.unit_resolution_support import ingest_auth as ingest_auth
from tests.unit_resolution_support import keyed, seen_channel


def _csv_rows(archive, member):
    csv.field_size_limit(sys.maxsize)
    return list(csv.DictReader(io.StringIO(archive.read(member).decode(), newline="")))


@pytest.mark.integration
def test_default_bundle_carries_every_component(export_run):
    run = export_run.run
    export_run.channel([0.0, 1.0])
    export_run.assay(
        export_run.sample(
            sample_time_hours=12.0,
            sample_ts_utc=NOW,
            volume_ml=60,
            withdrawal_kind="partial_harvest",
            kind_origin={"kind": "person", "actor": "Scientist", "at": NOW.isoformat()},
        ),
        resolved=False,
        value_numeric=4.2,
        method="HPLC",
        dilution_factor=2.0,
    )
    export_run.add(
        RunEvent(
            run_id=run.id,
            event_type="induction",
            trigger={"kind": "time"},
            event_ts_utc=NOW,
            event_ts_raw="2026-08-16 09:00",
            time_source="manual",
            timezone="UTC",
            description="IPTG added",
            created_by="operator",
        ),
        ProcessPhase(
            run_id=run.id,
            phase_type="feed",
            start_ts_utc=NOW,
            start_time_hours=12.0,
            end_time_hours=36.0,
        ),
        CurationAction(
            workspace_id=run.workspace_id,
            action_type="mark_invalid",
            actor="scientist",
            reason="sensor drift",
            before_state={"quality": "good"},
            after_state={"quality": "bad"},
            audit_target_metadata={"run_ids": [str(run.id)]},
        ),
        AuditLog(
            id=7,
            actor="operator",
            action="create",
            target_type="run",
            target_id=str(run.id),
            after_json={"run_id": str(run.id)},
            workspace_id=run.workspace_id,
            principal_id=UUID("11111111-1111-4111-8111-111111111111"),
            receipt_id=UUID("22222222-2222-4222-8222-222222222222"),
            change_reason="correction",
        ),
    )

    _, archive = export_run.bundle(BUNDLE_COMPONENTS)

    assert set(archive.namelist()) == {
        "manifest.json",
        "run.json",
        "curation_actions.json",
        "series.csv",
        "timeseries.csv",
        "samples.csv",
        "assays.csv",
        "events.csv",
        "phases.csv",
        "audit.jsonl",
    }
    assert json.loads(archive.read("run.json"))["name"] == "Fed-batch #7"
    assert json.loads(archive.read("curation_actions.json"))[0]["action_type"] == "mark_invalid"
    audit_row = json.loads(archive.read("audit.jsonl").splitlines()[0])
    assert audit_row["id"] == 7
    assert audit_row["principal_id"] == "11111111-1111-4111-8111-111111111111"
    assert audit_row["receipt_id"] == "22222222-2222-4222-8222-222222222222"
    assert audit_row["change_reason"] == "correction"
    assert audit_row["change_reason_note"] is None
    assay = _csv_rows(archive, "assays.csv")[0]
    assert assay["sample_code"] == "S-001"
    assert (assay["sample_volume_ml"], assay["withdrawal_kind"]) == ("60.0", "partial_harvest")
    assert json.loads(assay["kind_origin"])["actor"] == "Scientist"
    assert assay["value"] == ""
    assert (assay["reported_unit"], assay["reported_value"]) == ("g/L", "4.2")
    assert assay["ineligibility_reason"] == "acquisition_unresolved"
    event = _csv_rows(archive, "events.csv")[0]
    assert (event["event_type"], event["event_kind"]) == ("induction", "induction")
    assert datetime.fromisoformat(event["event_ts_utc"]) == NOW
    assert json.loads(event["kind_origin"])["rule_id"] == "event_kind_from_label"
    assert json.loads(event["trigger"]) == {"kind": "time"}
    assert _csv_rows(archive, "phases.csv")[0]["phase_type"] == "feed"
    manifest = _manifest(archive)
    assert manifest["run"]["id"] == str(run.id)
    assert manifest["metric_versions"] == [{"metric_code": "od_600", "metric_version": 1}]
    assert manifest["components"]["timeseries"] == {
        "included": True,
        "members": ["series.csv", "timeseries.csv"],
    }


@pytest.mark.integration
def test_include_selects_components_and_manifest_records_omissions(export_run):
    export_run.channel([0.0])

    _, archive = export_run.bundle({"timeseries"})

    assert set(archive.namelist()) == {"manifest.json", "series.csv", "timeseries.csv"}
    components = _manifest(archive)["components"]
    assert components["assays"] == {"included": False, "reason": NOT_REQUESTED}
    assert components["metadata"] == {"included": False, "reason": NOT_REQUESTED}


@pytest.mark.integration
def test_timeseries_keeps_every_measurement_at_full_resolution(export_run):
    export_run.channel([index * 0.01 for index in range(2500)], range(2500))

    _, archive = export_run.bundle({"timeseries"})

    lines = archive.read("timeseries.csv").decode().splitlines()
    assert len(lines) == 2500 + 1
    assert lines[0] == (
        "series_key,variable_code,unit,time_hours,value,quality,"
        "source_row_index,ineligibility_reason,reading_notes"
    )
    series_lines = archive.read("series.csv").decode().splitlines()
    assert len(series_lines) == 2
    assert series_lines[0] == (
        "series_key,variable_code,variable_display_name,unit,"
        "acquisition_id,series_id,data_source_id,column_name,series_descriptor"
    )


@pytest.mark.integration
@pytest.mark.core
def test_keyset_pages_carry_every_row_once_in_identity_order(export_run, monkeypatch):
    monkeypatch.setattr(run_export, "ROW_BATCH", 2)
    event_ids = [UUID(int=index) for index in (5, 1, 4, 2, 3)]
    export_run.add(
        *(
            RunEvent(id=event_id, run_id=export_run.run.id, event_type="feed")
            for event_id in event_ids
        )
    )
    db = export_run.db

    entities = [row.id for row in run_export._keyset_rows(db.query(RunEvent), RunEvent.id)]
    tuples = run_export._keyset_rows(db.query(RunEvent, RunEvent.event_type), RunEvent.id)

    assert entities == sorted(event_ids)
    assert [row[0].id for row in tuples] == sorted(event_ids)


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
        _, archive = _archive(list(iter_run_bundle(db, actor, run, frozenset(include))))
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
        readings = [
            FixtureReading(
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
            for code, hours in series
        ]
        establish_scientific_read_fixture(db, readings=readings)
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
        _, archive = _archive(
            list(iter_run_bundle(db, actor, run, frozenset({"timeseries", "assays"})))
        )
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
        json={"points": [points[2]], "reason": "Probe fault", "change_reason": "data_curation"},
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
            "change_reason": "correction",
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


@pytest.mark.integration
def test_timeseries_withholds_an_unavailable_value_when_the_unit_is_ineligible(export_run):
    first = export_run.channel([0.0], [float("nan")], quality="suspect")
    export_run.channel(
        [1.0],
        [float("nan")],
        reason="unit_evidence_unreviewed",
        quality="suspect",
        joins=first,
    )

    _, archive = export_run.bundle({"timeseries"})

    assert [
        (row["time_hours"], row["value"], row["quality"], row["ineligibility_reason"])
        for row in _csv_rows(archive, "timeseries.csv")
    ] == [
        ("0.0", "nan", "suspect", ""),
        ("1.0", "", "suspect", "unit_evidence_unreviewed"),
    ]


@pytest.mark.integration
def test_timeseries_neutralises_formula_cells_without_touching_numbers(export_run):
    export_run.channel([-1.5], [-2.5], code="=cmd|' /C calc'!A0")
    export_run.channel([0.5], [-0.25], display="@SUM(A1)", column="+HYPERLINK(1)")

    _, archive = export_run.bundle({"timeseries"})

    assert archive.read("timeseries.csv").decode().splitlines()[1:] == [
        "s1,'=cmd|' /C calc'!A0,AU,-1.5,-2.5,good,0,,",
        "s2,od_600,AU,0.5,-0.25,good,0,,",
    ]
    series_rows = _csv_rows(archive, "series.csv")
    assert series_rows[0]["variable_code"] == "'=cmd|' /C calc'!A0"
    assert series_rows[0]["column_name"] == "'=cmd|' /C calc'!A0"
    assert series_rows[1]["variable_display_name"] == "'@SUM(A1)"
    assert series_rows[1]["column_name"] == "'+HYPERLINK(1)"


@pytest.mark.integration
def test_large_run_streams_lazily_within_a_bounded_buffer(export_run, monkeypatch):
    monkeypatch.setattr(run_export, "BUNDLE_PREPARATION_SECONDS", 3600)
    fetched: list[str] = []
    fetch = run_export_timeseries.fetch_stored_channels

    def recording_fetch(*args, metric_codes, **kwargs):
        fetched.extend(metric_codes)
        return fetch(*args, metric_codes=metric_codes, **kwargs)

    monkeypatch.setattr(run_export_timeseries, "fetch_stored_channels", recording_fetch)
    codes = [f"metric_{index:02d}" for index in range(30)]
    times = [index * 0.001 for index in range(1000)]
    for code in codes:
        export_run.channel(times, [time * 1.5 for time in times], code=code)

    stream = export_run.stream({"timeseries"})
    first = next(stream)
    metrics_before_first_chunk = len(fetched)
    chunks, archive = _archive([first, *stream])

    assert metrics_before_first_chunk < len(codes) * 0.75
    assert fetched == codes
    assert len(chunks) > 1
    assert max(len(chunk) for chunk in chunks) < CHUNK_SIZE * 2
    lines = archive.read("timeseries.csv").decode().splitlines()
    assert len(lines) == len(codes) * len(times) + 1


@pytest.mark.integration
def test_archive_members_use_data_descriptors(export_run):
    export_run.channel([0.0])

    _, archive = export_run.bundle({"timeseries"})

    # 0x08 is set only when zipfile could not seek back to patch the local header.
    assert archive.getinfo("timeseries.csv").flag_bits & 0x08
    assert archive.getinfo("series.csv").flag_bits & 0x08


@pytest.mark.integration
def test_manifest_only_claims_members_the_archive_holds(export_run):
    export_run.channel([0.0])

    for component in BUNDLE_COMPONENTS:
        _, archive = export_run.bundle({component})

        entry = _manifest(archive)["components"][component]
        claimed = [
            member["member"] if isinstance(member, dict) else member for member in entry["members"]
        ]
        assert entry["included"] is True
        assert set(archive.namelist()) == {"manifest.json", *claimed}, component


@pytest.mark.core
@pytest.mark.integration
def test_audit_member_travels_only_for_a_workspace_admin(export_run, principal_factory):
    withheld = {"included": False, "reason": AUDIT_REQUIRES_ADMIN}
    for role in ("viewer", "technician", "scientist", None):
        member = principal_factory(role, workspace_id=export_run.run.workspace_id)

        _, archive = export_run.bundle({"audit"}, actor=member)

        assert archive.namelist() == ["manifest.json"], role
        assert _manifest(archive)["components"]["audit"] == withheld, role

    _, archive = export_run.bundle({"audit"})
    assert "audit.jsonl" in archive.namelist()


@pytest.mark.integration
def test_manifest_states_its_format_and_escaping_rule(export_run):
    """#477 parses this header, so its shape is part of the contract."""
    _, archive = export_run.bundle({"timeseries"})

    manifest = _manifest(archive)
    assert manifest["bundle_format_version"] == 5
    assert manifest["csv_formula_escaping"] == {
        "prefix": "'",
        "triggers": ["\t", "\r", "+", "-", "=", "@"],
        "leading_spaces_ignored": True,
        "plain_numbers_exempt": True,
    }


@pytest.mark.integration
def test_legacy_assays_export_without_curated_identity_or_unit(export_run):
    export_run.assay(export_run.sample(), unit=None, resolved=False, value_text="trace")

    _, archive = export_run.bundle({"assays"})

    assay = _csv_rows(archive, "assays.csv")[0]
    assert assay["value"] == "" and assay["reported_value"] == "trace"
    assert assay["ineligibility_reason"] == "acquisition_unresolved"


@pytest.mark.core
@pytest.mark.integration
def test_run_and_workspace_bundles_keep_every_form_of_assay_value(export_run, tmp_path):
    structured = {
        "peaks": [{"rt_min": 2.5, "area": 1e-07}, {"rt_min": 3, "area": None}],
        "note": 'a "quoted", µ-scale\nline',
        "=flag": True,
    }
    trace = [index / 7 for index in range(10_000)]
    values = {
        "NUM": {"value_numeric": 4.2},
        "CENSORED": {"value_numeric": 0.1, "censoring": "left"},
        "TEXT": {"value_text": '{"not": "structured"}'},
        "ABSENT": {},
        "OBJECT": {"value_json": structured},
        "LIST": {"value_json": [1, "two", [3.0]]},
        "EMPTY": {"value_json": {}},
        "TRACE": {"value_json": trace},
    }
    for code, value in values.items():
        export_run.assay(
            export_run.sample(sample_code=code), resolved="value_numeric" in value, **value
        )
    db, run = export_run.db, export_run.run

    _, run_archive = export_run.bundle({"assays"})
    prepared = prepare_workspace_bundle(db, export_run.actor)
    workspace_path = prepared.path.rename(tmp_path / "workspace.zip")

    report = verify_workspace_bundle(workspace_path)
    assert report.errors == []
    with zipfile.ZipFile(workspace_path) as workspace_archive:
        exported = [
            _csv_rows(run_archive, "assays.csv"),
            _csv_rows(workspace_archive, f"runs/{run.id}/assays.csv"),
        ]
    for rows in exported:
        cells = {row["sample_code"]: row for row in rows}
        assert {
            code: (row["value"], row["reported_value"], row["censoring"])
            for code, row in cells.items()
        } == {
            "NUM": ("4.2", "4.2", ""),
            "CENSORED": ("", "0.1", "left"),
            "TEXT": ("", '{"not": "structured"}', ""),
            **{code: ("", "", "") for code in ("ABSENT", "OBJECT", "LIST", "EMPTY", "TRACE")},
        }
        assert {
            code: json.loads(row["value_json"]) for code, row in cells.items() if row["value_json"]
        } == {
            "OBJECT": structured,
            "LIST": [1, "two", [3.0]],
            "EMPTY": {},
            "TRACE": trace,
        }


def test_bundle_filename_slugs_the_run_name():
    run = Run(id=uuid4(), name="Fed-batch #7 / pilot")

    assert bundle_filename(run) == f"fed-batch-7-pilot-{str(run.id)[:8]}.zip"
    assert bundle_filename(Run(id=uuid4(), name="!!!")).startswith("run-")


@pytest.mark.parametrize("include", ["timeseries,nope", "", "TIMESERIES", "timeseries,,assays"])
def test_parse_bundle_components_rejects_unknown_components(include):
    with pytest.raises(ValueError, match="unknown export components"):
        parse_bundle_components(include)


def test_parse_bundle_components_accepts_known_components():
    assert parse_bundle_components(" timeseries , audit ") == {"timeseries", "audit"}


@pytest.mark.integration
def test_run_bundle_exports_samples_without_assay_results(export_run):
    sample = export_run.sample(
        sample_code="W-012",
        sample_name="Mid-run withdrawal",
        sample_time_hours=12.0,
        sample_ts_utc=NOW,
        sample_ts_raw="2026-08-16T09:00:00Z",
        timezone="UTC",
        time_source="manual",
        source_type="manual",
        phase_label="feed",
        volume_ml=25.0,
        withdrawal_kind="analytical_sample",
        kind_origin={"kind": "person", "actor": "Scientist", "at": NOW.isoformat()},
        storage_condition={"temperature_c": -80.0, "origin": "measured"},
        correction_history=[{"field": "volume_ml", "before": 20.0, "after": 25.0}],
        created_at=NOW,
    )

    _, archive = export_run.bundle({"assays"})

    rows = _csv_rows(archive, "samples.csv")
    assert len(rows) == 1
    assert rows[0]["id"] == str(sample.id)
    assert rows[0]["sample_code"] == "W-012"
    assert rows[0]["volume_ml"] == "25.0"
    assert json.loads(rows[0]["storage_condition"]) == {
        "origin": "measured",
        "temperature_c": -80.0,
    }
    assert json.loads(rows[0]["correction_history"]) == [
        {"after": 25.0, "before": 20.0, "field": "volume_ml"}
    ]
    assert _csv_rows(archive, "assays.csv") == []
