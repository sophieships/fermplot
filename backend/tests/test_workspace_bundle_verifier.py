"""Unit tests for Workspace Bundle v1 portable models, schemas, verifier, and CLI."""

from __future__ import annotations

import csv
import io
import json
import stat
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.digests import sha256_hex
from app.portable.fermplot.cli import main
from app.portable.fermplot.workspace_bundle import verify_workspace_bundle
from app.portable.fermplot.workspace_bundle_models import (
    ASSAYS_HEADER,
    AUDIT_MEMBER,
    EVENTS_HEADER,
    MANIFEST_MEMBER,
    PHASES_HEADER,
    SERIES_HEADER,
    TIMESERIES_HEADER,
    WORKSPACE_MEMBER,
    ExperimentBundleRecord,
    RunDeclarationsRecord,
    RunRetainedResultsRecord,
    WorkspaceBundleCounts,
    WorkspaceBundleManifest,
    WorkspaceBundleMember,
    WorkspaceBundleWorkspaceRef,
    WorkspaceCatalogSnapshot,
    WorkspaceExportScope,
    WorkspaceInfo,
    WorkspaceMeta,
    bundle_json_schemas,
)

APP = Path(__file__).resolve().parents[1] / "app"
NOW = datetime(2026, 8, 16, 9, 0, tzinfo=timezone.utc)


def _csv_bytes(header: tuple[str, ...], rows: list[tuple[str, ...]]) -> bytes:
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow(row)
    return buf.getvalue().encode("utf-8")


def _default_series_rows() -> list[tuple[str, ...]]:
    acq_id = str(uuid4())
    src_id = str(uuid4())
    descriptor = json.dumps(
        {
            "acquisition": {"id": acq_id, "source_kind": "timeseries"},
            "metric_version": 1,
            "unit_symbol": "g/L",
            "catalog_fingerprint": "a" * 64,
        }
    )
    od_descriptor = json.dumps(
        {
            "acquisition": {"id": acq_id, "source_kind": "timeseries"},
            "metric_version": 1,
            "unit_symbol": None,
            "catalog_fingerprint": "a" * 64,
        }
    )
    return [
        (
            "s1",
            "glucose",
            "Glucose (g/L)",
            "g/L",
            acq_id,
            "acquisition-v1:series-1",
            src_id,
            "Glucose (g/L)",
            descriptor,
        ),
        (
            "s2",
            "od600",
            "OD 600",
            "",
            acq_id,
            "acquisition-v1:series-2",
            src_id,
            "OD 600",
            od_descriptor,
        ),
    ]


def _default_timeseries_rows() -> list[tuple[str, ...]]:
    return [
        ("s1", "glucose", "g/L", "0.5", "12.5", "good", "0", "", ""),
        ("s2", "od600", "", "0.5", "", "good", "0", "reported_unit_missing", ""),
    ]


def _write_valid_bundle(
    path: Path,
    *,
    tamper_member: tuple[str, bytes] | None = None,
    drop_member: str | None = None,
    drop_run_member: str | None = None,
    extra_member: tuple[str, bytes] | None = None,
    override_run_experiment_id: str | None = None,
    override_schema: tuple[str, dict[str, Any]] | None = None,
    drop_schema_declaration: str | None = None,
    manifest_overrides: dict[str, Any] | None = None,
    export_scope: WorkspaceExportScope = "full",
    include_audit_member: bool = True,
    audit_events_count: int | None = None,
    series_bytes: bytes | None = None,
    timeseries_bytes: bytes | None = None,
) -> Path:
    ws_id = uuid4()
    exp_id = uuid4()
    run_id = uuid4()

    files: dict[str, bytes] = {}
    schemas = bundle_json_schemas()
    for schema_path, schema_doc in schemas.items():
        doc = (
            override_schema[1]
            if override_schema is not None and schema_path == override_schema[0]
            else schema_doc
        )
        files[schema_path] = (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode()

    workspace_meta = WorkspaceMeta(
        workspace=WorkspaceInfo(
            id=ws_id,
            slug="offline-lab",
            name="Offline Lab",
            status="active",
            created_at=NOW,
            updated_at=NOW,
        ),
        vessels=[],
        catalog=WorkspaceCatalogSnapshot(),
    )
    files[WORKSPACE_MEMBER] = workspace_meta.model_dump_json(indent=2).encode()

    experiment = ExperimentBundleRecord(
        id=exp_id,
        workspace_id=ws_id,
        name="Feed optimization",
        status="active",
        experiment_type="optimization",
        record_revision=1,
        context_revision=1,
        created_at=NOW,
        updated_at=NOW,
    )
    files[f"experiments/{exp_id}/experiment.json"] = experiment.model_dump_json(indent=2).encode()

    run_prefix = f"runs/{run_id}"
    run_payload = {
        "id": str(run_id),
        "name": "Batch 1",
        "experiment_id": override_run_experiment_id or str(exp_id),
        "vessel_id": None,
    }
    files[f"{run_prefix}/run.json"] = json.dumps(run_payload, indent=2).encode()
    files[f"{run_prefix}/curation_actions.json"] = b"[]\n"
    files[f"{run_prefix}/series.csv"] = (
        series_bytes
        if series_bytes is not None
        else _csv_bytes(SERIES_HEADER, _default_series_rows())
    )
    files[f"{run_prefix}/timeseries.csv"] = (
        timeseries_bytes
        if timeseries_bytes is not None
        else _csv_bytes(TIMESERIES_HEADER, _default_timeseries_rows())
    )
    files[f"{run_prefix}/assays.csv"] = _csv_bytes(ASSAYS_HEADER, [])
    files[f"{run_prefix}/events.csv"] = _csv_bytes(EVENTS_HEADER, [])
    files[f"{run_prefix}/phases.csv"] = _csv_bytes(PHASES_HEADER, [])
    files[f"{run_prefix}/declarations.json"] = (
        RunDeclarationsRecord(run_id=run_id).model_dump_json(indent=2).encode()
    )
    files[f"{run_prefix}/retained_results.json"] = (
        RunRetainedResultsRecord(run_id=run_id).model_dump_json(indent=2).encode()
    )
    if include_audit_member:
        files[AUDIT_MEMBER] = (json.dumps({"id": 1, "action": "create"}) + "\n").encode()

    if drop_run_member is not None:
        files.pop(f"{run_prefix}/{drop_run_member}", None)

    members = [
        WorkspaceBundleMember(path=name, sha256=sha256_hex(content), bytes=len(content))
        for name, content in files.items()
    ]
    declared_schemas = [s for s in schemas if s != drop_schema_declaration]
    manifest = WorkspaceBundleManifest(
        export_scope=export_scope,
        generated_at=NOW,
        catalog_fingerprint="a" * 64,
        workspace=WorkspaceBundleWorkspaceRef(id=ws_id, name="Offline Lab"),
        counts=WorkspaceBundleCounts(
            experiments=1,
            runs=1,
            vessels=0,
            sources=0,
            omitted_sources=0,
            audit_events=(
                audit_events_count if audit_events_count is not None else int(include_audit_member)
            ),
        ),
        schemas=declared_schemas,
        members=members,
        omitted_sources=[],
    )
    manifest_payload = manifest.model_dump(mode="json")
    if manifest_overrides:
        manifest_payload.update(manifest_overrides)

    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            if name == drop_member:
                continue
            if tamper_member is not None and name == tamper_member[0]:
                archive.writestr(name, tamper_member[1])
            else:
                archive.writestr(name, content)
        if extra_member is not None:
            archive.writestr(extra_member[0], extra_member[1])
        archive.writestr(MANIFEST_MEMBER, json.dumps(manifest_payload, indent=2))
    return path


def test_generated_schemas_and_manifest_enforce_v4_run_bundle():
    schemas = bundle_json_schemas()
    assert set(schemas) == {
        "schemas/manifest.schema.json",
        "schemas/workspace.schema.json",
        "schemas/experiment.schema.json",
        "schemas/run-declarations.schema.json",
        "schemas/run-retained-results.schema.json",
    }
    manifest_schema = schemas["schemas/manifest.schema.json"]
    assert manifest_schema["properties"]["run_bundle_format_version"]["const"] == 4
    assert manifest_schema["additionalProperties"] is False

    base_payload: dict[str, Any] = {
        "bundle_format": "fermplot-workspace-bundle",
        "bundle_format_version": 1,
        "run_bundle_format_version": 4,
        "generated_at": NOW.isoformat(),
        "catalog_fingerprint": "a" * 64,
        "workspace": {"id": str(uuid4()), "name": "Offline Lab"},
        "counts": {
            "experiments": 0,
            "runs": 0,
            "vessels": 0,
            "sources": 0,
            "omitted_sources": 0,
            "audit_events": 0,
        },
        "schemas": list(schemas),
        "members": [],
        "omitted_sources": [],
    }
    parsed = WorkspaceBundleManifest.model_validate(base_payload)
    assert parsed.run_bundle_format_version == 4

    with pytest.raises(ValidationError):
        WorkspaceBundleManifest.model_validate({**base_payload, "run_bundle_format_version": 3})

    with pytest.raises(ValidationError):
        WorkspaceBundleManifest.model_validate({**base_payload, "unexpected_field": True})


def test_valid_bundle_passes_verifier_and_cli(tmp_path, monkeypatch, capsys):
    bundle_path = _write_valid_bundle(tmp_path / "valid.zip")

    report = verify_workspace_bundle(bundle_path)
    assert report.ok is True
    assert report.errors == []
    assert report.run_bundle_format_version == 4
    assert report.verified_members == report.member_count
    assert report.workspace_name == "Offline Lab"

    monkeypatch.setattr("sys.argv", ["fp", "verify-bundle", str(bundle_path), "--json"])
    main()
    cli_json = json.loads(capsys.readouterr().out)
    assert cli_json["ok"] is True
    assert cli_json["run_bundle_format_version"] == 4
    assert cli_json["verified_members"] == report.verified_members

    monkeypatch.setattr("sys.argv", ["fp", "verify-bundle", str(bundle_path)])
    main()
    text_out = capsys.readouterr().out
    assert text_out.startswith("OK:")


def test_empty_timeseries_run_passes_verification(tmp_path):
    bundle_path = _write_valid_bundle(
        tmp_path / "empty-ts.zip",
        series_bytes=_csv_bytes(SERIES_HEADER, []),
        timeseries_bytes=_csv_bytes(TIMESERIES_HEADER, []),
    )

    report = verify_workspace_bundle(bundle_path)
    assert report.ok is True
    assert report.errors == []


def test_tampered_member_bytes_fail_verification_and_cli(tmp_path, monkeypatch, capsys):
    same_length_tamper = b"{\n" + b" " * 10
    bundle_path = _write_valid_bundle(
        tmp_path / "tampered.zip",
        tamper_member=(AUDIT_MEMBER, same_length_tamper),
    )

    report = verify_workspace_bundle(bundle_path)
    assert report.ok is False
    assert any("mismatch" in err and AUDIT_MEMBER in err for err in report.errors)

    monkeypatch.setattr("sys.argv", ["fp", "verify-bundle", str(bundle_path), "--json"])
    with pytest.raises(SystemExit) as exit_info:
        main()
    assert exit_info.value.code == 1
    cli_json = json.loads(capsys.readouterr().out)
    assert cli_json["ok"] is False


def test_same_length_sha256_tamper_fails_verification(tmp_path):
    original_line = (json.dumps({"id": 1, "action": "create"}) + "\n").encode()
    tampered_line = (json.dumps({"id": 2, "action": "create"}) + "\n").encode()
    assert len(original_line) == len(tampered_line)
    bundle_path = _write_valid_bundle(
        tmp_path / "sha-tamper.zip",
        tamper_member=(AUDIT_MEMBER, tampered_line),
    )

    report = verify_workspace_bundle(bundle_path)
    assert report.ok is False
    assert any("sha256 mismatch" in err for err in report.errors)


def test_missing_member_fails_verification(tmp_path):
    bundle_path = _write_valid_bundle(tmp_path / "missing.zip", drop_member=WORKSPACE_MEMBER)

    report = verify_workspace_bundle(bundle_path)
    assert report.ok is False
    assert any("missing member" in err and WORKSPACE_MEMBER in err for err in report.errors)


def test_extra_unlisted_member_fails_verification(tmp_path):
    bundle_path = _write_valid_bundle(
        tmp_path / "extra.zip",
        extra_member=("unlisted/sneaky.txt", b"unexpected"),
    )

    report = verify_workspace_bundle(bundle_path)
    assert report.ok is False
    assert any("unlisted archive member" in err for err in report.errors)


@pytest.mark.parametrize(
    "unsafe_name",
    [
        "../escape.txt",
        "runs/../../escape.txt",
        "/etc/passwd",
        "runs\\backslash.txt",
        "C:drive-relative.txt",
    ],
)
def test_path_traversal_member_is_rejected_before_reading(tmp_path, unsafe_name):
    bundle_path = tmp_path / "traversal.zip"
    with zipfile.ZipFile(bundle_path, "w") as archive:
        archive.writestr(unsafe_name, b"payload")

    report = verify_workspace_bundle(bundle_path)
    assert report.ok is False
    assert any("unsafe" in err or "traversal" in err for err in report.errors)


def test_symlink_member_is_rejected(tmp_path):
    bundle_path = tmp_path / "symlink.zip"
    with zipfile.ZipFile(bundle_path, "w") as archive:
        info = zipfile.ZipInfo("link.txt")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(info, b"/etc/passwd")

    report = verify_workspace_bundle(bundle_path)
    assert report.ok is False
    assert any("symlink" in err for err in report.errors)


def test_byte_budget_exceeded_fails_verification(tmp_path):
    bundle_path = _write_valid_bundle(tmp_path / "over-budget.zip")

    report = verify_workspace_bundle(bundle_path, max_bytes=128)
    assert report.ok is False
    assert any("budget" in err for err in report.errors)


def test_bad_or_missing_embedded_schema_fails_verification(tmp_path):
    stale_manifest_schema = bundle_json_schemas()["schemas/manifest.schema.json"]
    stale_manifest_schema["properties"]["run_bundle_format_version"]["const"] = 3
    bad_schema_path = _write_valid_bundle(
        tmp_path / "stale-schema.zip",
        override_schema=("schemas/manifest.schema.json", stale_manifest_schema),
    )
    report = verify_workspace_bundle(bad_schema_path)
    assert report.ok is False
    assert any(
        "schemas/manifest.schema.json" in err and "does not match generated schema" in err
        for err in report.errors
    )

    missing_decl_path = _write_valid_bundle(
        tmp_path / "missing-schema-decl.zip",
        drop_schema_declaration="schemas/manifest.schema.json",
    )
    decl_report = verify_workspace_bundle(missing_decl_path)
    assert decl_report.ok is False
    assert any("missing required schema declaration" in err for err in decl_report.errors)


def test_v3_run_manifest_and_v3_timeseries_layout_are_rejected(tmp_path):
    v3_manifest_bundle = _write_valid_bundle(
        tmp_path / "v3-manifest.zip",
        manifest_overrides={"run_bundle_format_version": 3},
    )
    v3_report = verify_workspace_bundle(v3_manifest_bundle)
    assert v3_report.ok is False
    assert any("invalid manifest.json" in err for err in v3_report.errors)

    missing_series_bundle = _write_valid_bundle(
        tmp_path / "missing-series.zip",
        drop_run_member="series.csv",
    )
    missing_report = verify_workspace_bundle(missing_series_bundle)
    assert missing_report.ok is False
    assert any("missing required member series.csv" in err for err in missing_report.errors)

    v3_ts_header = (
        "time_hours",
        "variable_code",
        "variable_display_name",
        "unit",
        "value",
        "quality",
        "acquisition_id",
        "series_id",
        "series_descriptor",
        "observation_origin",
        "ineligibility_reason",
        "reading_notes",
    )
    v3_ts_bundle = _write_valid_bundle(
        tmp_path / "v3-ts-header.zip",
        timeseries_bytes=_csv_bytes(v3_ts_header, []),
    )
    v3_ts_report = verify_workspace_bundle(v3_ts_bundle)
    assert v3_ts_report.ok is False
    assert any("timeseries.csv: CSV header mismatch" in err for err in v3_ts_report.errors)


def test_series_and_timeseries_cross_checks_reject_corrupt_rows(tmp_path):
    unknown_key_bundle = _write_valid_bundle(
        tmp_path / "unknown-key.zip",
        timeseries_bytes=_csv_bytes(
            TIMESERIES_HEADER,
            [("s99", "glucose", "g/L", "0.5", "12.5", "good", "0", "", "")],
        ),
    )
    unknown_report = verify_workspace_bundle(unknown_key_bundle)
    assert unknown_report.ok is False
    assert any("unknown series_key 's99'" in err for err in unknown_report.errors)

    mismatched_unit_bundle = _write_valid_bundle(
        tmp_path / "mismatched-unit.zip",
        timeseries_bytes=_csv_bytes(
            TIMESERIES_HEADER,
            [("s1", "glucose", "mg/L", "0.5", "12.5", "good", "0", "", "")],
        ),
    )
    mismatch_report = verify_workspace_bundle(mismatched_unit_bundle)
    assert mismatch_report.ok is False
    assert any("variable_code/unit mismatch" in err for err in mismatch_report.errors)

    rows = _default_series_rows()
    dup_series_bundle = _write_valid_bundle(
        tmp_path / "dup-series.zip",
        series_bytes=_csv_bytes(SERIES_HEADER, [rows[0], rows[0]]),
    )
    dup_report = verify_workspace_bundle(dup_series_bundle)
    assert dup_report.ok is False
    assert any("duplicate series_key 's1'" in err for err in dup_report.errors)

    bad_descriptor_row = (*rows[0][:8], "not-json")
    bad_desc_bundle = _write_valid_bundle(
        tmp_path / "bad-descriptor.zip",
        series_bytes=_csv_bytes(SERIES_HEADER, [bad_descriptor_row]),
    )
    desc_report = verify_workspace_bundle(bad_desc_bundle)
    assert desc_report.ok is False
    assert any("invalid series_descriptor JSON" in err for err in desc_report.errors)


def test_broken_referential_integrity_fails(tmp_path):
    bad_ref = _write_valid_bundle(
        tmp_path / "bad-ref.zip",
        override_run_experiment_id=str(uuid4()),
    )
    ref_report = verify_workspace_bundle(bad_ref)
    assert ref_report.ok is False
    assert any("unknown experiment_id" in err for err in ref_report.errors)


def test_verify_bundle_cli_import_boundary_in_fresh_interpreter(tmp_path):
    bundle_path = _write_valid_bundle(tmp_path / "isolated.zip")
    script = """
import sys
sys.path.insert(0, sys.argv.pop(1))
from fermplot.cli import main
try:
    main()
finally:
    forbidden = ("sqlalchemy", "fastapi", "app.services", "app.db", "app.models", "app.api")
    assert not any(m == f or m.startswith(f + ".") for f in forbidden for m in sys.modules)
"""
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            script,
            APP / "portable",
            "verify-bundle",
            bundle_path,
            "--json",
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "Traceback" not in result.stderr
    assert json.loads(result.stdout)["ok"] is True


def test_scientific_export_scope_verification_rules(tmp_path):
    valid_scientific = _write_valid_bundle(
        tmp_path / "scientific-valid.zip",
        export_scope="scientific",
        include_audit_member=False,
    )
    ok_report = verify_workspace_bundle(valid_scientific)
    assert ok_report.ok is True, ok_report.errors
    assert ok_report.export_scope == "scientific"

    scientific_with_audit = _write_valid_bundle(
        tmp_path / "scientific-with-audit.zip",
        export_scope="scientific",
        include_audit_member=True,
        audit_events_count=0,
    )
    with_audit_report = verify_workspace_bundle(scientific_with_audit)
    assert with_audit_report.ok is False
    assert any("unexpected member for scientific export" in err for err in with_audit_report.errors)

    scientific_nonzero_count = _write_valid_bundle(
        tmp_path / "scientific-nonzero-audit.zip",
        export_scope="scientific",
        include_audit_member=False,
        audit_events_count=2,
    )
    nonzero_report = verify_workspace_bundle(scientific_nonzero_count)
    assert nonzero_report.ok is False
    assert any("audit_events == 0" in err for err in nonzero_report.errors)

    full_missing_audit = _write_valid_bundle(
        tmp_path / "full-missing-audit.zip",
        export_scope="full",
        include_audit_member=False,
    )
    missing_audit_report = verify_workspace_bundle(full_missing_audit)
    assert missing_audit_report.ok is False
    assert any(
        f"missing required member: {AUDIT_MEMBER}" in err for err in missing_audit_report.errors
    )
