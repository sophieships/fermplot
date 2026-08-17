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
    MISSING_SOURCE_FILE,
    NOT_REQUESTED,
    bundle_filename,
    iter_run_bundle,
    parse_bundle_components,
)

NOW = datetime(2026, 8, 16, 9, 0, tzinfo=timezone.utc)


class FakeQuery:
    """Chainable query double that replays preset rows."""

    def __init__(self, rows):
        self._rows = list(rows)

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
        ("UploadedFile",): "uploaded_files",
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
        uploaded_files=[],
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


def test_audit_member_requires_workspace_admin():
    """A non-admin bundle must omit audit rows and say why."""
    run = _run()
    db = FakeExportDB(audit_logs=[])

    _, archive = _bundle(db, run, {"audit"}, actor=_principal("scientist"))

    assert archive.namelist() == ["manifest.json"]
    assert _manifest(archive)["components"]["audit"] == {
        "included": False,
        "reason": AUDIT_REQUIRES_ADMIN,
    }


def test_sources_carry_stored_files_and_report_missing_ones():
    """Only uploads still on disk are packed; the rest are named in the manifest."""
    from app.api.endpoints.upload import resolve_upload_path

    data_source_id = str(uuid4())
    stored = resolve_upload_path(f"{data_source_id}/run.csv")
    stored.parent.mkdir(parents=True, exist_ok=True)
    stored.write_bytes(b"time,od600\n0,0.1\n")

    run = _run()
    db = FakeExportDB(
        uploaded_files=[
            SimpleNamespace(
                id=uuid4(),
                filename="run.csv",
                file_path=f"{data_source_id}/run.csv",
                file_size=stored.stat().st_size,
                created_at=NOW,
            ),
            SimpleNamespace(
                id=uuid4(),
                filename="gone.csv",
                file_path=f"{data_source_id}/gone.csv",
                file_size=10,
                created_at=NOW,
            ),
        ]
    )

    _, archive = _bundle(db, run, {"sources"})

    assert archive.read("sources/run.csv") == b"time,od600\n0,0.1\n"
    assert _manifest(archive)["components"]["sources"] == {
        "included": True,
        "members": ["sources/run.csv"],
        "omitted": [{"filename": "gone.csv", "reason": MISSING_SOURCE_FILE}],
    }


def test_large_run_streams_in_multiple_chunks():
    """A large run must reach the client in pieces, not as one buffered archive."""
    run = _run()
    rows = [_measurement_row(index * 0.001, value_numeric=index * 1.5) for index in range(30000)]
    db = FakeExportDB(measurements=rows, metric_versions=[("od600", 1)])

    chunks, archive = _bundle(db, run, {"timeseries"})

    assert len(chunks) > 1
    assert len(archive.read("timeseries.csv").decode().splitlines()) == len(rows) + 1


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
