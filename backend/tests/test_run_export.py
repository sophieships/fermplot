"""Tests for the streamed run export bundle service."""

import io
import json
import zipfile
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.schemas.auth import Principal, WorkspaceAccess
from app.services.run_export import (
    AUDIT_REQUIRES_ADMIN,
    BUNDLE_COMPONENTS,
    BUNDLE_FORMAT_VERSION,
    CHUNK_SIZE,
    COMPONENT_MEMBERS,
    MISSING_SOURCE_FILE,
    NO_DURABLE_UPLOAD,
    NO_SOURCE_PATH,
    NOT_REQUESTED,
    UNSAFE_SOURCE_PATH,
    bundle_filename,
    iter_run_bundle,
    parse_bundle_components,
)

NOW = datetime(2026, 8, 16, 9, 0, tzinfo=timezone.utc)


class FakeQuery:
    """Chainable query double that replays preset rows.

    Rows are kept unmaterialized so a test can prove the export pulls them
    lazily rather than reading a whole run before it streams.
    """

    def __init__(self, rows):
        self._rows = rows

    def _same(self, *args, **kwargs):
        return self

    filter = _same
    join = _same
    outerjoin = _same
    select_from = _same
    order_by = _same
    distinct = _same
    yield_per = _same

    def all(self):
        return list(self._rows)

    def __iter__(self):
        return iter(self._rows)


class FakeExportDB:
    """DB double that dispatches export queries by their selected entities."""

    DISPATCH = {
        ("Measurement", "MeasurementType"): "measurements",
        (
            "MeasurementType.code",
            "Measurement.measurement_type_version",
        ): "metric_versions",
        ("AssayResult", "Sample", "MeasurementType", "Unit"): "assays",
        ("RunEvent",): "events",
        ("ProcessPhase",): "phases",
        ("CurationAction",): "curation_actions",
        ("AuditLog",): "audit_logs",
        ("DataSource", "UploadedFile"): "data_source_uploads",
    }

    def __init__(self, **rows):
        self.rows = rows

    def query(self, *entities):
        signature = tuple(
            entity.__name__ if isinstance(entity, type) else str(entity) for entity in entities
        )
        name = self.DISPATCH.get(signature)
        if name is None:
            raise AssertionError(f"unexpected export query for {signature}")
        return FakeQuery(self.rows.get(name, []))


def _principal(role: str | None = None) -> Principal:
    workspace = (
        WorkspaceAccess(id=uuid4(), slug="lab", name="Lab", role=role)
        if role is not None
        else None
    )
    return Principal(
        id=uuid4(),
        display_name="tester",
        principal_type="service",
        roles=["admin"],
        active_workspace=workspace,
    )


def _run(**overrides):
    values = {
        "id": uuid4(),
        "workspace_id": uuid4(),
        "name": "Fed-batch #7",
        "description": "pilot",
        "status": "completed",
        "data_revision": 0,
        "timezone": "UTC",
        "run_start_ts_utc": NOW,
        "run_end_ts_utc": NOW + timedelta(hours=48),
        "run_metadata": {"program": "alpha"},
        "experiment_id": uuid4(),
        "created_at": NOW,
        "updated_at": NOW,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _measurement_row(time_hours, value_numeric=1.0, *, code="od600", display=None, value_text=None):
    measurement = SimpleNamespace(
        id=uuid4(),
        time_hours=time_hours,
        value_numeric=value_numeric,
        value_text=value_text,
        quality="good",
        measurement_metadata={"unit_symbol": "AU", "variable_display_name": display}
        if display
        else {"unit_symbol": "AU"},
    )
    metric = SimpleNamespace(code=code, name="OD 600")
    return (measurement, metric)


def _bundle(db, run, include, actor=None):
    chunks = list(iter_run_bundle(db, actor or _principal("admin"), run, include))
    archive = zipfile.ZipFile(io.BytesIO(b"".join(chunks)))
    assert archive.testzip() is None
    return chunks, archive


def _manifest(archive):
    return json.loads(archive.read("manifest.json"))


def test_default_bundle_carries_every_component():
    """The default include set must produce the documented bundle members."""
    run = _run()
    db = FakeExportDB(
        measurements=[_measurement_row(0.0), _measurement_row(1.0)],
        metric_versions=[("od600", 3)],
        assays=[
            (
                SimpleNamespace(
                    id=uuid4(),
                    value_numeric=4.2,
                    value_text=None,
                    quality="good",
                    method="HPLC",
                    dilution_factor=2.0,
                ),
                SimpleNamespace(sample_code="S-001", sample_time_hours=12.0, sample_ts_utc=NOW),
                SimpleNamespace(code="glucose", name="Glucose"),
                SimpleNamespace(symbol="g/L"),
            )
        ],
        events=[
            SimpleNamespace(
                id=uuid4(),
                event_type="induction",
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
                affected_measurement_ids=[str(uuid4())],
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
                hash_version=2,
                row_hash="hash",
                prev_hash=None,
            )
        ],
        data_source_uploads=[],
    )

    _, archive = _bundle(db, run, set(BUNDLE_COMPONENTS))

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
    assert archive.read("assays.csv").decode().splitlines()[1] == (
        "S-001,12.0,2026-08-16 09:00:00+00:00,glucose,Glucose,g/L,4.2,good,HPLC,2.0"
    )
    assert archive.read("events.csv").decode().splitlines()[1].startswith(
        f"{db.rows['events'][0].id},induction,2026-08-16 09:00:00+00:00"
    )
    assert "feed" in archive.read("phases.csv").decode()
    manifest = _manifest(archive)
    assert manifest["run"]["id"] == str(run.id)
    assert manifest["metric_versions"] == [{"metric_code": "od600", "metric_version": 3}]
    assert manifest["components"]["timeseries"] == {
        "included": True,
        "members": ["timeseries.csv"],
    }


def test_include_selects_components_and_manifest_records_omissions():
    """Unrequested components must be absent and explained in the manifest."""
    run = _run()
    db = FakeExportDB(measurements=[_measurement_row(0.0)], metric_versions=[("od600", 1)])

    _, archive = _bundle(db, run, {"timeseries"})

    assert set(archive.namelist()) == {"manifest.json", "timeseries.csv"}
    components = _manifest(archive)["components"]
    assert components["assays"] == {"included": False, "reason": NOT_REQUESTED}
    assert components["metadata"] == {"included": False, "reason": NOT_REQUESTED}


def test_timeseries_keeps_every_measurement_at_full_resolution():
    """The export must not downsample the way the plotting read does."""
    run = _run()
    rows = [_measurement_row(index * 0.01, value_numeric=index) for index in range(2500)]
    db = FakeExportDB(measurements=rows, metric_versions=[("od600", 1)])

    _, archive = _bundle(db, run, {"timeseries"})

    lines = archive.read("timeseries.csv").decode().splitlines()
    assert len(lines) == len(rows) + 1
    assert lines[0] == "time_hours,variable_code,variable_display_name,unit,value,quality"


def test_timeseries_neutralises_formula_cells_without_touching_numbers():
    """Metric identity from source files must not arrive as a live formula."""
    run = _run()
    db = FakeExportDB(
        measurements=[
            _measurement_row(-1.5, value_numeric=-2.5, code="=cmd|' /C calc'!A0"),
            _measurement_row(
                0.5, value_numeric=None, value_text="-not a number", display="@SUM(A1)"
            ),
        ],
        metric_versions=[],
    )

    _, archive = _bundle(db, run, {"timeseries"})

    rows = archive.read("timeseries.csv").decode().splitlines()[1:]
    assert rows[0] == "-1.5,'=cmd|' /C calc'!A0,OD 600,AU,-2.5,good"
    assert rows[1] == "0.5,od600,'@SUM(A1),AU,'-not a number,good"


def _data_source(source_type="csv_upload"):
    return SimpleNamespace(id=uuid4(), source_type=source_type, created_at=NOW)


def _upload(filename, file_path):
    return SimpleNamespace(id=uuid4(), filename=filename, file_path=file_path, created_at=NOW)


def _stored(relative_path, payload=b"time,od600\n0,0.1\n"):
    from app.api.endpoints.upload import resolve_upload_path

    path = resolve_upload_path(relative_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return path


def test_sources_carry_stored_files_and_name_them_in_the_manifest():
    """A packed upload keeps its original filename beside its archive member."""
    data_source_id = str(uuid4())
    stored = _stored(f"{data_source_id}/run.csv")
    run = _run()
    db = FakeExportDB(
        data_source_uploads=[
            (_data_source(), _upload("run.csv", f"{data_source_id}/run.csv")),
        ]
    )

    _, archive = _bundle(db, run, {"sources"})

    assert archive.read("sources/run.csv") == stored.read_bytes()
    assert _manifest(archive)["components"]["sources"] == {
        "included": True,
        "members": [{"member": "sources/run.csv", "filename": "run.csv"}],
        "omitted": [],
    }


@pytest.mark.parametrize(
    ("upload", "reason"),
    [
        (_upload("gone.csv", f"{uuid4()}/gone.csv"), MISSING_SOURCE_FILE),
        (_upload("nopath.csv", None), NO_SOURCE_PATH),
        (_upload("escape.csv", "../../etc/passwd"), UNSAFE_SOURCE_PATH),
        (None, NO_DURABLE_UPLOAD),
    ],
)
def test_sources_report_each_reason_a_file_cannot_travel(upload, reason):
    """Every source the bundle cannot carry is named with its own reason."""
    run = _run()
    data_source = _data_source()
    db = FakeExportDB(data_source_uploads=[(data_source, upload)])

    _, archive = _bundle(db, run, {"sources"})

    entry = _manifest(archive)["components"]["sources"]
    assert entry["members"] == []
    assert entry["omitted"] == [
        {
            "filename": upload.filename if upload is not None else "",
            "data_source_id": str(data_source.id),
            "source_type": "csv_upload",
            "reason": reason,
        }
    ]


def test_same_named_uploads_stay_distinct_and_traceable():
    """Two uploads sharing a basename must not collapse into one member."""
    first_id, second_id = str(uuid4()), str(uuid4())
    _stored(f"{first_id}/run.csv", b"first\n")
    _stored(f"{second_id}/run.csv", b"second\n")
    run = _run()
    db = FakeExportDB(
        data_source_uploads=[
            (_data_source(), _upload("run.csv", f"{first_id}/run.csv")),
            (_data_source(), _upload("run.csv", f"{second_id}/run.csv")),
        ]
    )

    _, archive = _bundle(db, run, {"sources"})

    assert archive.read("sources/run.csv") == b"first\n"
    assert archive.read("sources/run-2.csv") == b"second\n"
    members = _manifest(archive)["components"]["sources"]["members"]
    assert [entry["filename"] for entry in members] == ["run.csv", "run.csv"]


def test_source_member_names_cannot_escape_the_sources_directory():
    """A hostile stored filename must not become a path for the extractor."""
    data_source_id = str(uuid4())
    _stored(f"{data_source_id}/evil.csv")
    run = _run()
    db = FakeExportDB(
        data_source_uploads=[
            (_data_source(), _upload("..\\..\\evil.csv", f"{data_source_id}/evil.csv")),
        ]
    )

    _, archive = _bundle(db, run, {"sources"})

    member = archive.namelist()[-1]
    assert member == "sources/.._.._evil.csv"
    tail = member.removeprefix("sources/")
    assert "/" not in tail and "\\" not in tail


def test_large_run_streams_lazily_within_a_bounded_buffer():
    """The client must get bytes before the run has been read, and never a whole archive.

    Both halves matter: pulling one chunk must not consume every row (laziness),
    and no chunk may grow far past the drain threshold (bounded buffering).
    """
    total_rows = 30000
    consumed = 0

    def rows():
        nonlocal consumed
        for index in range(total_rows):
            consumed += 1
            yield _measurement_row(index * 0.001, value_numeric=index * 1.5)

    run = _run()
    db = FakeExportDB(measurements=rows(), metric_versions=[("od600", 1)])

    stream = iter_run_bundle(db, _principal("admin"), run, {"timeseries"})
    first = next(stream)
    rows_before_first_chunk = consumed
    chunks = [first, *stream]

    assert rows_before_first_chunk < total_rows * 0.75
    assert len(chunks) > 1
    assert max(len(chunk) for chunk in chunks) < CHUNK_SIZE * 2
    archive = zipfile.ZipFile(io.BytesIO(b"".join(chunks)))
    assert archive.testzip() is None
    assert len(archive.read("timeseries.csv").decode().splitlines()) == total_rows + 1


def test_archive_members_use_data_descriptors():
    """The streamed archive must stay in the unseekable, descriptor-writing mode."""
    run = _run()
    db = FakeExportDB(measurements=[_measurement_row(0.0)], metric_versions=[("od600", 1)])

    _, archive = _bundle(db, run, {"timeseries"})

    # 0x08 is set only when zipfile could not seek back to patch the local header.
    assert archive.getinfo("timeseries.csv").flag_bits & 0x08


@pytest.mark.parametrize("component", BUNDLE_COMPONENTS)
def test_manifest_only_claims_members_the_archive_holds(component):
    """Per component, the manifest's claim and the archive must agree exactly."""
    run = _run()
    db = FakeExportDB(
        measurements=[_measurement_row(0.0)],
        metric_versions=[("od600", 1)],
        assays=[],
        events=[],
        phases=[],
        curation_actions=[],
        audit_logs=[],
        data_source_uploads=[],
    )

    _, archive = _bundle(db, run, {component})

    entry = _manifest(archive)["components"][component]
    claimed = [
        member["member"] if isinstance(member, dict) else member for member in entry["members"]
    ]
    assert entry["included"] is True
    assert set(archive.namelist()) == {"manifest.json", *claimed}
    assert claimed == list(COMPONENT_MEMBERS[component])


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
def test_audit_member_travels_only_for_a_workspace_admin(role, expected):
    """Below admin — and with no resolved workspace at all — audit stays behind."""
    run = _run()
    db = FakeExportDB(audit_logs=[])

    _, archive = _bundle(db, run, {"audit"}, actor=_principal(role))

    assert ("audit.jsonl" in archive.namelist()) is expected
    if not expected:
        assert _manifest(archive)["components"]["audit"] == {
            "included": False,
            "reason": AUDIT_REQUIRES_ADMIN,
        }


def test_manifest_states_its_format_and_escaping_rule():
    """#477 parses this header, so its shape is part of the contract."""
    run = _run()
    db = FakeExportDB(measurements=[], metric_versions=[])

    _, archive = _bundle(db, run, {"timeseries"})

    manifest = _manifest(archive)
    assert manifest["bundle_format_version"] == BUNDLE_FORMAT_VERSION
    assert manifest["csv_formula_escaping"] == {
        "prefix": "'",
        "triggers": ["\t", "\r", "+", "-", "=", "@"],
        "leading_spaces_ignored": True,
        "plain_numbers_exempt": True,
    }


def test_legacy_rows_export_without_curated_identity_or_unit():
    """Legacy shapes this repo still serves must not drop out of the export."""
    run = _run()
    legacy = (
        SimpleNamespace(
            id=uuid4(),
            time_hours=1.0,
            value_numeric=7.0,
            value_text=None,
            quality="suspect",
            measurement_metadata={"variable_name": "legacy_od"},
        ),
        None,
    )
    db = FakeExportDB(
        measurements=[legacy],
        metric_versions=[(None, None)],
        assays=[
            (
                SimpleNamespace(
                    id=uuid4(),
                    value_numeric=None,
                    value_text="trace",
                    quality="good",
                    method=None,
                    dilution_factor=None,
                ),
                SimpleNamespace(sample_code="S-001", sample_time_hours=None, sample_ts_utc=None),
                SimpleNamespace(code="glucose", name="Glucose"),
                None,
            )
        ],
    )

    _, archive = _bundle(db, run, {"timeseries", "assays"})

    assert archive.read("timeseries.csv").decode().splitlines()[1] == (
        "1.0,legacy_od,legacy_od,,7.0,suspect"
    )
    assert archive.read("assays.csv").decode().splitlines()[1] == (
        "S-001,,,glucose,Glucose,,trace,good,,"
    )
    assert _manifest(archive)["metric_versions"] == [
        {"metric_code": None, "metric_version": None}
    ]


def test_bundle_filename_slugs_the_run_name():
    """The attachment name must be a safe slug plus a run id prefix."""
    run = _run(name="Fed-batch #7 / pilot")

    assert bundle_filename(run) == f"fed-batch-7-pilot-{str(run.id)[:8]}.zip"
    assert bundle_filename(_run(name="!!!")).startswith("run-")


@pytest.mark.parametrize("include", ["timeseries,nope", "", "TIMESERIES", "timeseries,,assays"])
def test_parse_bundle_components_rejects_unknown_components(include):
    """Unknown or empty components must be refused, not silently dropped."""
    with pytest.raises(ValueError):
        parse_bundle_components(include)


def test_parse_bundle_components_accepts_known_components():
    """Whitespace around known component names is tolerated."""
    assert parse_bundle_components(" timeseries , audit ") == {"timeseries", "audit"}
