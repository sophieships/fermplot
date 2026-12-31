"""Integration tests for GET /api/workspace-export and offline recomputation."""

from __future__ import annotations

import csv
import io
import json
import math
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.endpoints import workspace_export as workspace_export_endpoint
from app.db.database import ScientificReadUnavailable, SessionLocal
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    AuditAction,
    AuditLog,
    Experiment,
    MeasurementType,
    Run,
    RunCalibration,
    RunOpeningAmount,
    Sample,
    TargetType,
    Vessel,
    Workspace,
)
from app.portable.fermplot.cli import main as fp_cli_main
from app.portable.fermplot.workspace_bundle import (
    AUDIT_MEMBER,
    MANIFEST_MEMBER,
    WORKSPACE_MEMBER,
    verify_workspace_bundle,
)
from app.schemas.auth import Principal, WorkspaceAccess
from app.services import workspace_export
from app.services.run_export import BundleTooLarge, SourceChecksumMismatch
from app.services.workspace_export import prepare_workspace_bundle
from tests.database_synchronization import _count_statements
from tests.factories.users import commit_membership, commit_user, session_authorization
from tests.retained_execution_fixtures import (
    prepare,
    publish,
)
from tests.retained_execution_fixtures import (
    scalar_fixture as scalar_fixture,
)
from tests.run_export_fixtures import export_run as export_run
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    create_run,
    ingest_session,
    manual_result,
    manual_sample,
)
from tests.unit_resolution_support import (
    ingest_auth as ingest_auth,
)

pytestmark = [pytest.mark.integration]


def _make_workspace_with_admin(slug: str, name: str) -> tuple[UUID, str]:
    ws_id = uuid4()
    with SessionLocal() as db:
        db.add(Workspace(id=ws_id, slug=slug, name=name))
        db.commit()
    user_id = commit_user(f"admin-{uuid4().hex}@example.test", display_name=f"{name} Admin")
    commit_membership(user_id, ws_id, "admin")
    return ws_id, session_authorization(user_id)


@pytest.mark.core
@pytest.mark.parametrize("role", ["viewer", "technician", "scientist"])
def test_non_admin_roles_cannot_export_workspace(client, ingest_auth, role):
    auth = ingest_session(role)
    response = client.get(
        "/api/workspace-export",
        headers={"Authorization": auth, "X-Workspace-ID": str(INGEST_WORKSPACE_ID)},
    )
    assert response.status_code == 403
    assert response.json()["detail"] == {"code": "workspace_permission_denied"}


@pytest.mark.core
def test_hidden_workspace_returns_404_for_export(client, ingest_auth):
    other_ws_id, _ = _make_workspace_with_admin(f"hidden-{uuid4().hex[:8]}", "Hidden Workspace")
    response = client.get(
        "/api/workspace-export",
        headers={"Authorization": ingest_auth, "X-Workspace-ID": str(other_ws_id)},
    )
    assert response.status_code == 404


@pytest.mark.core
def test_workspace_admin_export_is_isolated_verified_and_audited(
    client, ingest_auth, tmp_path, monkeypatch, capsys
):
    other_ws_id, _ = _make_workspace_with_admin(f"other-{uuid4().hex[:8]}", "Foreign Workspace")
    run_id = create_run("Primary Workspace Run")
    other_exp_id = uuid4()
    other_run_id = uuid4()
    other_vessel_id = uuid4()
    primary_vessel_id = uuid4()
    primary_exp_id = uuid4()

    with SessionLocal() as db:
        primary_vessel = Vessel(
            id=primary_vessel_id,
            workspace_id=INGEST_WORKSPACE_ID,
            name="Primary Vessel 1",
            total_volume_l=5.0,
            tank_diameter_m=0.16,
            impeller_type="rushton_turbine",
            impeller_count=2,
            impeller_diameter_m=0.055,
            baffle_count=4,
            sparger_type="ring",
        )
        primary_exp = Experiment(
            id=primary_exp_id,
            workspace_id=INGEST_WORKSPACE_ID,
            name="Primary Study",
            status="active",
            experiment_type="optimization",
        )
        foreign_vessel = Vessel(
            id=other_vessel_id,
            workspace_id=other_ws_id,
            name="Foreign Secret Vessel",
            total_volume_l=10.0,
            tank_diameter_m=0.22,
            impeller_type="rushton_turbine",
            impeller_count=2,
            impeller_diameter_m=0.075,
            baffle_count=4,
            sparger_type="ring",
        )
        foreign_exp = Experiment(
            id=other_exp_id,
            workspace_id=other_ws_id,
            name="Foreign Secret Study",
            status="active",
            experiment_type="comparison",
        )
        foreign_run = Run(
            id=other_run_id,
            workspace_id=other_ws_id,
            experiment_id=other_exp_id,
            vessel_id=other_vessel_id,
            name="Foreign Secret Run",
        )
        db.add_all([primary_vessel, primary_exp, foreign_vessel, foreign_exp])
        db.flush()
        db.add(foreign_run)
        db.flush()
        primary_run = db.get(Run, UUID(run_id))
        assert primary_run is not None
        primary_run.experiment_id = primary_exp_id
        primary_run.vessel_id = primary_vessel_id
        db.add(
            AuditLog(
                actor="foreign-actor",
                action=AuditAction.CREATE,
                target_type=TargetType.RUN,
                target_id=str(other_run_id),
                workspace_id=other_ws_id,
            )
        )
        db.commit()

    prepared_path: Path | None = None
    original_prepare = workspace_export_endpoint.prepare_workspace_bundle

    def capture_prepare(snapshot, actor):
        nonlocal prepared_path
        bundle = original_prepare(snapshot, actor)
        prepared_path = bundle.path
        assert prepared_path.exists()
        return bundle

    monkeypatch.setattr(workspace_export_endpoint, "prepare_workspace_bundle", capture_prepare)

    response = client.get(
        "/api/workspace-export",
        headers={"Authorization": ingest_auth, "X-Workspace-ID": str(INGEST_WORKSPACE_ID)},
    )
    assert response.status_code == 200, response.text
    assert prepared_path is not None and not prepared_path.exists()
    assert response.headers["content-type"] == "application/zip"
    assert "no-store" in response.headers["cache-control"].lower()

    archive_path = tmp_path / "workspace.zip"
    archive_path.write_bytes(response.content)

    report = verify_workspace_bundle(archive_path)
    assert report.ok is True, report.errors
    assert report.bundle_format_version == 2
    assert report.run_bundle_format_version == 5
    assert report.workspace_id == str(INGEST_WORKSPACE_ID)

    monkeypatch.setattr("sys.argv", ["fp", "verify-bundle", str(archive_path), "--json"])
    fp_cli_main()
    cli_report = json.loads(capsys.readouterr().out)
    assert cli_report["ok"] is True
    assert cli_report["run_bundle_format_version"] == 5

    with zipfile.ZipFile(archive_path, "r") as archive:
        names = set(archive.namelist())
        manifest = json.loads(archive.read(MANIFEST_MEMBER))
        assert manifest["bundle_format_version"] == 2
        assert manifest["run_bundle_format_version"] == 5
        assert manifest["counts"]["experiments"] >= 1
        assert manifest["counts"]["runs"] >= 1
        assert manifest["counts"]["vessels"] >= 1
        assert f"experiments/{primary_exp_id}/experiment.json" in names
        assert f"runs/{run_id}/run.json" in names
        assert f"runs/{run_id}/series.csv" in names
        assert f"runs/{run_id}/timeseries.csv" in names

        all_text = b"".join(archive.read(name) for name in sorted(names))
        for secret in (
            str(other_ws_id),
            str(other_exp_id),
            str(other_run_id),
            str(other_vessel_id),
            "Foreign Secret Vessel",
            "Foreign Secret Study",
            "Foreign Secret Run",
            "foreign-actor",
        ):
            assert secret.encode() not in all_text

        audit_lines = [
            json.loads(line)
            for line in archive.read(AUDIT_MEMBER).decode("utf-8").splitlines()
            if line.strip()
        ]
        assert all(row["workspace_id"] == str(INGEST_WORKSPACE_ID) for row in audit_lines)

    with SessionLocal() as db:
        export_audits = (
            db.query(AuditLog)
            .filter(
                AuditLog.workspace_id == INGEST_WORKSPACE_ID,
                AuditLog.action == AuditAction.EXPORT,
                AuditLog.target_type == TargetType.WORKSPACE,
                AuditLog.target_id == str(INGEST_WORKSPACE_ID),
            )
            .all()
        )
        assert len(export_audits) == 1
        assert export_audits[0].after_json is not None
        assert export_audits[0].after_json["bundle_format"] == "fermplot-workspace-bundle"
        assert export_audits[0].after_json["run_bundle_format_version"] == 5


def test_manual_structured_assays_reach_both_downloads(client, ingest_auth):
    headers = {"Authorization": ingest_auth}
    run_id = create_run("Structured assay run")
    sample_id = manual_sample(client, headers, run_id)
    glucose = {"measurement_type_code": "glucose", "unit_symbol": "g/L"}
    profile = {"peaks": [{"rt_min": 2.5, "area": 11}], "operator_note": None}
    for method, value in (
        ("object", {"value_json": profile}),
        ("list", {"value_json": [0.1, 0.2]}),
        ("text", {"value_text": "trace"}),
        ("numeric", {"value_numeric": 3.5}),
    ):
        manual_result(client, headers, sample_id, method=method, **glucose, **value)

    downloads = {
        "assays.csv": client.get(f"/api/runs/{run_id}/export", headers=headers),
        f"runs/{run_id}/assays.csv": client.get(
            "/api/workspace-export",
            headers={**headers, "X-Workspace-ID": str(INGEST_WORKSPACE_ID)},
        ),
    }

    for member, response in downloads.items():
        assert response.status_code == 200, response.text
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            text = archive.read(member).decode()
        rows = {row["method"]: row for row in csv.DictReader(io.StringIO(text, newline=""))}
        assert json.loads(rows["object"]["value_json"]) == profile
        assert json.loads(rows["list"]["value_json"]) == [0.1, 0.2]
        assert (rows["object"]["reported_value"], rows["list"]["reported_value"]) == ("", "")
        assert (rows["text"]["reported_value"], rows["text"]["value_json"]) == ("trace", "")
        assert (rows["numeric"]["reported_value"], rows["numeric"]["value_json"]) == ("3.5", "")


@pytest.mark.parametrize(
    ("exc_factory", "expected_status", "expected_code", "expect_retry", "expect_fallback_hint"),
    [
        (BundleTooLarge, 413, "workspace_export_too_large", False, True),
        (SourceChecksumMismatch, 503, "source_checksum_mismatch", False, False),
        (ScientificReadUnavailable, 503, "scientific_read_unavailable", True, True),
    ],
)
def test_workspace_export_coded_refusals(
    client,
    ingest_auth,
    monkeypatch,
    exc_factory,
    expected_status,
    expected_code,
    expect_retry,
    expect_fallback_hint,
):
    def fail_prepare(_db, _actor):
        raise exc_factory()

    monkeypatch.setattr(workspace_export_endpoint, "prepare_workspace_bundle", fail_prepare)
    response = client.get(
        "/api/workspace-export",
        headers={"Authorization": ingest_auth, "X-Workspace-ID": str(INGEST_WORKSPACE_ID)},
    )
    assert response.status_code == expected_status
    detail = response.json()["detail"]
    assert detail["code"] == expected_code
    assert isinstance(detail["message"], str) and detail["message"]
    if expect_fallback_hint:
        assert "pg_dump" in detail["message"]
        assert "runs" in detail["message"].lower()
    assert "no-store" in response.headers["cache-control"].lower()
    if expect_retry:
        assert response.headers.get("retry-after") == "1"


def test_oversized_workspace_stops_after_counting_points(export_run, monkeypatch):
    export_run.channel(range(500))
    export_run.channel(range(500), code="temperature", unit="C")
    db = export_run.db
    workspace = db.get_one(Workspace, export_run.run.workspace_id)
    monkeypatch.setattr(workspace_export, "WORKSPACE_BUNDLE_MAX_BYTES", 9000)

    with _count_statements(db.get_bind()) as statements, pytest.raises(BundleTooLarge):
        list(workspace_export.iter_workspace_bundle(db, export_run.actor, workspace))

    assert len(statements) == 1


def test_workspace_export_enforces_256_mib_and_30s_guards_in_service(
    client, ingest_auth, monkeypatch
):
    create_run("Budget Guard Run")

    monkeypatch.setattr("app.services.workspace_export.WORKSPACE_BUNDLE_MAX_BYTES", 64)
    too_large = client.get(
        "/api/workspace-export",
        headers={"Authorization": ingest_auth, "X-Workspace-ID": str(INGEST_WORKSPACE_ID)},
    )
    assert too_large.status_code == 413
    assert too_large.json()["detail"]["code"] == "workspace_export_too_large"
    assert "pg_dump" in too_large.json()["detail"]["message"]

    monkeypatch.undo()
    monkeypatch.setattr(
        "app.services.workspace_export.WORKSPACE_BUNDLE_PREPARATION_SECONDS",
        0,
    )
    timed_out = client.get(
        "/api/workspace-export",
        headers={"Authorization": ingest_auth, "X-Workspace-ID": str(INGEST_WORKSPACE_ID)},
    )
    assert timed_out.status_code == 503
    assert timed_out.json()["detail"]["code"] == "scientific_read_unavailable"
    assert timed_out.headers.get("retry-after") == "1"
    assert "pg_dump" in timed_out.json()["detail"]["message"]


def test_workspace_export_aborts_and_cleans_temp_file_on_audit_failure(
    client, ingest_auth, monkeypatch
):
    create_run("Audit Failure Cleanup Run")
    prepared_paths: list[Path] = []
    real_prepare = workspace_export_endpoint.prepare_workspace_bundle

    def track_prepare(db, actor):
        prepared = real_prepare(db, actor)
        prepared_paths.append(prepared.path)
        return prepared

    def fail_audit(*args, **kwargs):
        raise RuntimeError("audit insert failed")

    monkeypatch.setattr(workspace_export_endpoint, "prepare_workspace_bundle", track_prepare)
    monkeypatch.setattr(workspace_export_endpoint, "record_export_audit", fail_audit)

    with pytest.raises(RuntimeError, match="audit insert failed"):
        client.get(
            "/api/workspace-export",
            headers={"Authorization": ingest_auth, "X-Workspace-ID": str(INGEST_WORKSPACE_ID)},
        )

    assert len(prepared_paths) == 1
    assert not prepared_paths[0].exists()


def test_offline_recomputation_from_exported_workspace_bundle(
    scalar_fixture, monkeypatch, tmp_path, capsys
):
    """Export a workspace with measurements + retained scalar result and recompute offline."""
    monkeypatch.setattr(
        "app.services.run_export_sources.resolve_upload_path",
        lambda rel: (scalar_fixture.root / rel).resolve(),
    )

    prepared, guard = prepare(scalar_fixture)
    published = publish(scalar_fixture, prepared, guard)
    expected_scalar = published.scalar.value
    assert expected_scalar == pytest.approx(2.0)

    exp_id = uuid4()
    vessel_id = uuid4()
    with Session(scalar_fixture.engine) as db:
        metric = db.scalar(select(MeasurementType).where(MeasurementType.code == "glucose"))
        assert metric is not None
        vessel = Vessel(
            id=vessel_id,
            workspace_id=DEVELOPMENT_SANDBOX_ID,
            name="Benchtop 2L",
            total_volume_l=2.0,
            tank_diameter_m=0.13,
            impeller_type="rushton_turbine",
            impeller_count=2,
            impeller_diameter_m=0.045,
            baffle_count=4,
            sparger_type="ring",
        )
        experiment = Experiment(
            id=exp_id,
            workspace_id=DEVELOPMENT_SANDBOX_ID,
            name="Recomputation Study",
            status="active",
            experiment_type="characterization",
        )
        db.add_all([vessel, experiment])
        db.flush()
        run = db.get(Run, scalar_fixture.run_id)
        assert run is not None
        run.experiment_id = exp_id
        run.vessel_id = vessel_id
        db.add(
            RunCalibration(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                run_id=run.id,
                metric_id=metric.id,
                g_per_l_per_unit=0.42,
                note="Gravimetric calibration",
                principal_id=scalar_fixture.actor.id,
                actor_name=scalar_fixture.actor.display_name,
                declared_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
            )
        )
        db.add(
            RunOpeningAmount(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                run_id=run.id,
                species="glucose",
                reason="Media prepared glucose-free",
                principal_id=scalar_fixture.actor.id,
                actor_name=scalar_fixture.actor.display_name,
                declared_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
            )
        )
        db.add(
            Sample(
                id=uuid4(),
                run_id=run.id,
                sample_code="W-NO-ASSAY",
                sample_time_hours=1.5,
                volume_ml=15.0,
                withdrawal_kind="analytical_sample",
                kind_origin={
                    "kind": "person",
                    "actor": "Scientist",
                    "at": "2026-01-01T00:00:00+00:00",
                },
                storage_condition={"temperature_c": -20.0, "origin": "measured"},
                correction_history=[{"field": "volume_ml", "before": 10.0, "after": 15.0}],
            )
        )
        db.commit()

    admin_actor = Principal(
        id=scalar_fixture.actor.id,
        display_name=scalar_fixture.actor.display_name,
        principal_type="user",
        roles=["admin"],
        active_workspace=WorkspaceAccess(
            id=DEVELOPMENT_SANDBOX_ID,
            slug="development-sandbox",
            name="Sandbox",
            role="admin",
        ),
    )

    with Session(scalar_fixture.engine) as db:
        bundle = prepare_workspace_bundle(db, admin_actor)

    archive_path = tmp_path / bundle.filename
    archive_path.write_bytes(bundle.path.read_bytes())
    bundle.path.unlink(missing_ok=True)

    # Everything below runs strictly offline against the ZIP bytes with zero DB access.
    report = verify_workspace_bundle(archive_path)
    assert report.ok is True, report.errors
    assert report.run_bundle_format_version == 5

    monkeypatch.setattr("sys.argv", ["fp", "verify-bundle", str(archive_path), "--json"])
    fp_cli_main()
    assert json.loads(capsys.readouterr().out)["ok"] is True

    with zipfile.ZipFile(archive_path, "r") as archive:
        workspace_doc = json.loads(archive.read(WORKSPACE_MEMBER))
        metric_codes = {m["code"] for m in workspace_doc["catalog"]["measurement_types"]}
        unit_symbols = {u["symbol"] for u in workspace_doc["catalog"]["units"]}
        assert "glucose" in metric_codes
        assert "g/L" in unit_symbols
        assert any(v["id"] == str(vessel_id) for v in workspace_doc["vessels"])

        run_prefix = f"runs/{scalar_fixture.run_id}"
        declarations = json.loads(archive.read(f"{run_prefix}/declarations.json"))
        assert len(declarations["calibrations"]) == 1
        assert declarations["calibrations"][0]["g_per_l_per_unit"] == pytest.approx(0.42)
        assert len(declarations["opening_amounts"]) == 1
        assert declarations["opening_amounts"][0]["species"] == "glucose"

        source_bytes = archive.read(f"{run_prefix}/sources/input.csv")
        assert source_bytes == scalar_fixture.source_path.read_bytes()

        manifest_doc = json.loads(archive.read("manifest.json"))
        assert manifest_doc["counts"]["samples"] == 1
        assert len(manifest_doc["included_sources"]) == 1
        inc = manifest_doc["included_sources"][0]
        assert inc["run_id"] == str(scalar_fixture.run_id)
        assert inc["member"] == f"{run_prefix}/sources/input.csv"
        assert inc["filename"] == "input.csv"
        assert inc["source_type"] == "csv_upload"
        assert inc["integrity"] == "verified_sha256"

        with archive.open(f"{run_prefix}/samples.csv") as raw_samples:
            sample_rows = list(
                csv.DictReader(io.TextIOWrapper(raw_samples, encoding="utf-8", newline=""))
            )
        assert len(sample_rows) == 1
        assert sample_rows[0]["sample_code"] == "W-NO-ASSAY"
        assert sample_rows[0]["volume_ml"] == "15.0"
        assert json.loads(sample_rows[0]["storage_condition"]) == {
            "origin": "measured",
            "temperature_c": -20.0,
        }
        assert json.loads(sample_rows[0]["correction_history"]) == [
            {"after": 15.0, "before": 10.0, "field": "volume_ml"}
        ]

        retained = json.loads(archive.read(f"{run_prefix}/retained_results.json"))
        assert len(retained["analysis_runs"]) == 1
        exported_result = retained["analysis_runs"][0]["results"][0]["scalar_outputs"]
        assert exported_result["method"] == "sample_mean:v1"
        assert exported_result["outcome"] == "value"

        with archive.open(f"{run_prefix}/series.csv") as raw_series:
            series_rows = list(
                csv.DictReader(io.TextIOWrapper(raw_series, encoding="utf-8", newline=""))
            )
        glucose_series = {
            row["series_key"]: row for row in series_rows if row["variable_code"] == "glucose"
        }
        assert list(glucose_series) == ["s1"]
        assert glucose_series["s1"]["unit"] == "g/L"
        descriptor = json.loads(glucose_series["s1"]["series_descriptor"])
        assert descriptor["unit_symbol"] == "g/L"

        eligible_values: list[float] = []
        with archive.open(f"{run_prefix}/timeseries.csv") as raw:
            reader = csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8", newline=""))
            for row in reader:
                if row["series_key"] not in glucose_series:
                    continue
                assert row["variable_code"] == glucose_series[row["series_key"]]["variable_code"]
                assert row["unit"] == glucose_series[row["series_key"]]["unit"]
                if row["quality"] != "good":
                    continue
                if row["ineligibility_reason"] != "":
                    continue
                if row["value"] == "":
                    continue
                parsed = float(row["value"])
                if math.isfinite(parsed):
                    eligible_values.append(parsed)

        assert eligible_values == [1.0, 3.0]
        recomputed_mean = sum(eligible_values) / len(eligible_values)
        assert recomputed_mean == pytest.approx(exported_result["value"])
        assert len(eligible_values) == exported_result["accounting"]["included"]
