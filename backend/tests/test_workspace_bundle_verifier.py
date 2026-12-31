"""Unit tests for Workspace Bundle portable models, schemas, verifier, and CLI."""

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
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from app.core.digests import payload_digest, sha256_hex
from app.portable.fermplot.cli import main
from app.portable.fermplot.workspace_bundle import verify_workspace_bundle
from app.portable.fermplot.workspace_bundle_models import (
    ASSAYS_HEADER,
    AUDIT_MEMBER,
    EVENTS_HEADER,
    MANIFEST_MEMBER,
    PHASES_HEADER,
    SAMPLES_HEADER,
    SERIES_HEADER,
    TIMESERIES_HEADER,
    WORKSPACE_MEMBER,
    ArtifactBundleRecord,
    ArtifactDependencyRecord,
    ArtifactInputManifestRecord,
    ArtifactMaterializationRecord,
    ArtifactVersionRecord,
    BoardBundleRecord,
    BoardCitationRecord,
    BoardItemRecord,
    BundleAttribution,
    CompletionEffectsPinRecord,
    EffectsCaptureRecord,
    ExperimentBundleRecord,
    ExperimentConfirmationRecord,
    ExperimentEffectsCapturesRecord,
    PlanRevisionEffectsPinRecord,
    ReportBundleRecord,
    ReportPublicationCitationRecord,
    ReportPublicationItemRecord,
    RunDeclarationsRecord,
    RunRetainedResultsRecord,
    WorkspaceBundleCounts,
    WorkspaceBundleIncludedSource,
    WorkspaceBundleManifest,
    WorkspaceBundleMember,
    WorkspaceBundleWorkspaceRef,
    WorkspaceCatalogSnapshot,
    WorkspaceExportScope,
    WorkspaceInfo,
    WorkspaceMeta,
)
from app.portable.fermplot.workspace_bundle_schemas import bundle_json_schemas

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
    assays_bytes: bytes | None = None,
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
    files[f"{run_prefix}/samples.csv"] = _csv_bytes(SAMPLES_HEADER, [])
    files[f"{run_prefix}/assays.csv"] = (
        assays_bytes if assays_bytes is not None else _csv_bytes(ASSAYS_HEADER, [])
    )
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


def test_generated_schemas_and_manifest_enforce_v5_run_bundle():
    schemas = bundle_json_schemas()
    assert set(schemas) == {
        "schemas/manifest.schema.json",
        "schemas/workspace.schema.json",
        "schemas/experiment.schema.json",
        "schemas/experiment-effects-captures.schema.json",
        "schemas/run-declarations.schema.json",
        "schemas/run-retained-results.schema.json",
        "schemas/report.schema.json",
        "schemas/artifact.schema.json",
        "schemas/board.schema.json",
    }
    manifest_schema = schemas["schemas/manifest.schema.json"]
    assert manifest_schema["properties"]["run_bundle_format_version"]["const"] == 5
    assert manifest_schema["additionalProperties"] is False

    base_payload: dict[str, Any] = {
        "bundle_format": "fermplot-workspace-bundle",
        "bundle_format_version": 2,
        "run_bundle_format_version": 5,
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
    assert parsed.run_bundle_format_version == 5
    assert (
        parsed.counts.reports,
        parsed.counts.artifacts,
        parsed.counts.boards,
        parsed.counts.effects_captures,
    ) == (0, 0, 0, 0)

    with pytest.raises(ValidationError):
        WorkspaceBundleManifest.model_validate({**base_payload, "run_bundle_format_version": 3})

    with pytest.raises(ValidationError):
        WorkspaceBundleManifest.model_validate({**base_payload, "unexpected_field": True})


def test_valid_bundle_passes_verifier_and_cli(tmp_path, monkeypatch, capsys):
    bundle_path = _write_valid_bundle(tmp_path / "valid.zip")

    report = verify_workspace_bundle(bundle_path)
    assert report.ok is True
    assert report.errors == []
    assert report.run_bundle_format_version == 5
    assert report.verified_members == report.member_count
    assert report.workspace_name == "Offline Lab"

    monkeypatch.setattr("sys.argv", ["fp", "verify-bundle", str(bundle_path), "--json"])
    main()
    cli_json = json.loads(capsys.readouterr().out)
    assert cli_json["ok"] is True
    assert cli_json["run_bundle_format_version"] == 5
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

    nested_name = f"runs/{uuid4()}/audit.jsonl"
    nested_audit_path = tmp_path / "scientific-nested-audit.zip"
    with (
        zipfile.ZipFile(valid_scientific, "r") as src,
        zipfile.ZipFile(nested_audit_path, "w", zipfile.ZIP_DEFLATED) as dst,
    ):
        for info in src.infolist():
            if info.filename != MANIFEST_MEMBER:
                dst.writestr(info.filename, src.read(info.filename))
        nested_bytes = b"{}\n"
        dst.writestr(nested_name, nested_bytes)
        manifest_doc = json.loads(src.read(MANIFEST_MEMBER))
        manifest_doc["members"].append(
            {"path": nested_name, "sha256": sha256_hex(nested_bytes), "bytes": len(nested_bytes)}
        )
        dst.writestr(MANIFEST_MEMBER, json.dumps(manifest_doc, indent=2))
    nested_report = verify_workspace_bundle(nested_audit_path)
    assert nested_report.ok is False
    assert any(
        f"unexpected member for scientific export: {nested_name}" in err
        for err in nested_report.errors
    )


def _write_complete_outputs_bundle(
    path: Path,
    *,
    mutate_files: Any = None,
    counts_override: dict[str, int] | None = None,
    manifest_overrides: dict[str, Any] | None = None,
) -> Path:
    ws_id = uuid4()
    exp_id = uuid4()
    run_id = uuid4()
    art_id = uuid4()
    ver_id = uuid4()
    mat_id = uuid4()
    man_id = uuid4()
    note_id = uuid4()
    note_ver_id = uuid4()
    note_mat_id = uuid4()
    note_man_id = uuid4()
    board_id = uuid4()
    note_item_id = uuid4()
    pub_id = uuid4()
    cap_id = uuid4()
    resp_id = uuid4()
    plan_id = uuid4()
    snap_id = uuid4()
    digest = "b" * 64
    # Values whose JSON spelling differs between Python, PostgreSQL and pydantic.
    effects_payload = {
        "kind": "effects:v1",
        "model_version": 48,
        "estimates": [1.0, 1e-07, 0.1 + 0.2, 1e16, None],
        "unit": "µmol/L",
    }
    notes_payload = {"kind": "markdown:v1"}
    author = BundleAttribution(
        principal_id=uuid4(),
        principal_type="user",
        actor_name="Lab Scientist",
        credential_kind="session",
    )

    files: dict[str, bytes] = {}
    schemas = bundle_json_schemas()
    for schema_path, schema_doc in schemas.items():
        files[schema_path] = (json.dumps(schema_doc, indent=2, sort_keys=True) + "\n").encode()

    files[WORKSPACE_MEMBER] = (
        WorkspaceMeta(
            workspace=WorkspaceInfo(
                id=ws_id,
                slug="complete-lab",
                name="Complete Lab",
                status="active",
                created_at=NOW,
                updated_at=NOW,
            ),
            vessels=[],
            catalog=WorkspaceCatalogSnapshot(),
        )
        .model_dump_json(indent=2)
        .encode()
    )
    files[f"experiments/{exp_id}/experiment.json"] = (
        ExperimentBundleRecord(
            id=exp_id,
            workspace_id=ws_id,
            name="Effects study",
            status="active",
            experiment_type="optimization",
            record_revision=1,
            context_revision=1,
            created_at=NOW,
            updated_at=NOW,
        )
        .model_dump_json(indent=2)
        .encode()
    )
    files[f"experiments/{exp_id}/effects_captures.json"] = (
        ExperimentEffectsCapturesRecord(
            experiment_id=exp_id,
            workspace_id=ws_id,
            captures=[
                EffectsCaptureRecord(
                    id=cap_id,
                    response_id=resp_id,
                    plan_revision_id=plan_id,
                    model_version=48,
                    cause="artifact",
                    payload_digest=digest,
                    inputs_digest=digest,
                    payload={"response_id": str(resp_id), "outcome": "fitted"},
                    replay_manifest_ids=[man_id],
                    created_at=NOW,
                )
            ],
            completion_pins=[
                CompletionEffectsPinRecord(
                    snapshot_id=snap_id, response_id=resp_id, capture_id=cap_id
                )
            ],
            plan_revision_pins=[
                PlanRevisionEffectsPinRecord(
                    plan_revision_id=plan_id, response_id=resp_id, capture_id=cap_id
                )
            ],
            confirmations=[
                ExperimentConfirmationRecord(
                    unit_id=uuid4(),
                    plan_revision_id=plan_id,
                    change_id=uuid4(),
                    response_id=resp_id,
                    spec_version_id=uuid4(),
                    record_revision=2,
                    committed_at=NOW,
                    payload={"response_id": str(resp_id), "prediction": {"estimate": 3.0}},
                )
            ],
        )
        .model_dump_json(indent=2)
        .encode()
    )

    def saved_artifact(
        ids: tuple[UUID, UUID, UUID, UUID],
        kind: str,
        manifest_kind: str,
        payload: dict[str, Any],
        dependency: ArtifactDependencyRecord,
    ) -> bytes:
        artifact_id, version_id, materialization_id, manifest_id = ids
        record = ArtifactBundleRecord(
            id=artifact_id,
            workspace_id=ws_id,
            kind=kind,
            title="Peak effects",
            state="active",
            record_revision=1,
            version_count=1,
            head_version_id=version_id,
            head_materialization_id=materialization_id,
            author=author,
            created_at=NOW,
            versions=[
                ArtifactVersionRecord(
                    id=version_id,
                    version_number=1,
                    title="Peak effects",
                    spec_schema_version=1,
                    spec={"kind": kind},
                    definition_hash=digest,
                    author=author,
                    created_at=NOW,
                )
            ],
            materializations=[
                ArtifactMaterializationRecord(
                    id=materialization_id,
                    version_id=version_id,
                    input_manifest_id=manifest_id,
                    payload=payload,
                    payload_bytes=42,
                    payload_hash=payload_digest(payload),
                    presentation_hash=digest,
                    input_vector_hash=digest,
                    dedup_key=digest,
                    warnings=[],
                    renderer_profile="interactive-v1",
                    renderer_build="artifact-payload-1",
                    captured_at=NOW,
                    created_at=NOW,
                    input_manifest=ArtifactInputManifestRecord(
                        id=manifest_id,
                        manifest_kind=manifest_kind,
                        schema_version=1,
                        root_sha256=digest,
                        selection={},
                        edge_count=1,
                        created_at=NOW,
                        dependencies=[dependency],
                    ),
                )
            ],
        )
        return record.model_dump_json(indent=2).encode()

    files[f"artifacts/{art_id}/artifact.json"] = saved_artifact(
        (art_id, ver_id, mat_id, man_id),
        "effects:v1",
        "prepared_study:v1",
        effects_payload,
        ArtifactDependencyRecord(
            ordinal=0,
            edge_kind="effects_capture",
            experiment_id=exp_id,
            response_id=resp_id,
            capture_id=cap_id,
        ),
    )
    files[f"artifacts/{note_id}/artifact.json"] = saved_artifact(
        (note_id, note_ver_id, note_mat_id, note_man_id),
        "markdown:v1",
        "citations:v1",
        notes_payload,
        ArtifactDependencyRecord(
            ordinal=0, edge_kind="materialization", materialization_id=mat_id, digest=digest
        ),
    )
    files[f"boards/{board_id}/board.json"] = (
        BoardBundleRecord(
            id=board_id,
            workspace_id=ws_id,
            title="Effects board",
            state="active",
            record_revision=1,
            item_count=2,
            author=author,
            created_at=NOW,
            items=[
                BoardItemRecord(
                    id=uuid4(),
                    item_key="effects",
                    position=1,
                    artifact_id=art_id,
                    kind="effects:v1",
                    binding="pinned",
                    pinned_version_id=ver_id,
                    pinned_materialization_id=mat_id,
                    layout={"width": "full"},
                    origin="manual",
                    author=author,
                    created_at=NOW,
                ),
                BoardItemRecord(
                    id=note_item_id,
                    item_key="notes",
                    position=2,
                    artifact_id=note_id,
                    kind="markdown:v1",
                    binding="current",
                    origin="manual",
                    author=author,
                    created_at=NOW,
                    citations=[
                        BoardCitationRecord(
                            id=uuid4(),
                            item_id=note_item_id,
                            narrative_kind="markdown:v1",
                            ordinal=0,
                            evidence_item_key="effects",
                            cited_artifact_id=art_id,
                            cited_version_id=ver_id,
                            cited_materialization_id=mat_id,
                            cited_payload_hash=payload_digest(effects_payload),
                            created_at=NOW,
                        )
                    ],
                ),
            ],
        )
        .model_dump_json(indent=2)
        .encode()
    )
    files[f"reports/{pub_id}/report.json"] = (
        ReportBundleRecord(
            id=pub_id,
            workspace_id=ws_id,
            board_id=board_id,
            board_revision=1,
            edition_number=1,
            title="Effects report edition 1",
            item_count=2,
            chart_panel_count=0,
            retained_point_count=0,
            catalogue_epoch=1,
            manifest={
                "schema_version": 1,
                "manifest_kind": "publication:v1",
                "items": [
                    {
                        "item_key": key,
                        "materialization_id": str(materialization_id),
                        "payload_hash": payload_digest(payload),
                        "payload": payload,
                    }
                    for key, materialization_id, payload in (
                        ("effects", mat_id, effects_payload),
                        ("notes", note_mat_id, notes_payload),
                    )
                ],
            },
            manifest_bytes=56,
            manifest_hash=digest,
            renderer_profile="publication-v1",
            acknowledged_narrative=True,
            acknowledged_sources=True,
            acknowledged_warnings=True,
            acknowledged_pins=True,
            author=author,
            receipt_id=uuid4(),
            published_at=NOW,
            created_at=NOW,
            items=[
                ReportPublicationItemRecord(
                    ordinal=0,
                    item_key="effects",
                    artifact_id=art_id,
                    version_id=ver_id,
                    materialization_id=mat_id,
                    input_manifest_id=man_id,
                    kind="effects:v1",
                    definition_hash=digest,
                    payload_hash=payload_digest(effects_payload),
                    presentation_hash=digest,
                    input_vector_hash=digest,
                    payload_bytes=42,
                    retained_point_count=0,
                    layout={"width": "full"},
                ),
                ReportPublicationItemRecord(
                    ordinal=1,
                    item_key="notes",
                    artifact_id=note_id,
                    version_id=note_ver_id,
                    materialization_id=note_mat_id,
                    input_manifest_id=note_man_id,
                    kind="markdown:v1",
                    definition_hash=digest,
                    payload_hash=payload_digest(notes_payload),
                    presentation_hash=digest,
                    input_vector_hash=digest,
                    payload_bytes=42,
                    retained_point_count=0,
                ),
            ],
            citations=[
                ReportPublicationCitationRecord(
                    narrative_item_key="notes",
                    ordinal=0,
                    evidence_item_key="effects",
                    cited_artifact_id=art_id,
                    cited_version_id=ver_id,
                    cited_materialization_id=mat_id,
                    cited_payload_hash=payload_digest(effects_payload),
                )
            ],
        )
        .model_dump_json(indent=2)
        .encode()
    )

    run_prefix = f"runs/{run_id}"
    files[f"{run_prefix}/run.json"] = json.dumps(
        {"id": str(run_id), "name": "Run 1", "experiment_id": str(exp_id), "vessel_id": None}
    ).encode()
    files[f"{run_prefix}/curation_actions.json"] = b"[]\n"
    files[f"{run_prefix}/series.csv"] = _csv_bytes(SERIES_HEADER, [])
    files[f"{run_prefix}/timeseries.csv"] = _csv_bytes(TIMESERIES_HEADER, [])
    files[f"{run_prefix}/samples.csv"] = _csv_bytes(SAMPLES_HEADER, [])
    files[f"{run_prefix}/assays.csv"] = _csv_bytes(ASSAYS_HEADER, [])
    files[f"{run_prefix}/events.csv"] = _csv_bytes(EVENTS_HEADER, [])
    files[f"{run_prefix}/phases.csv"] = _csv_bytes(PHASES_HEADER, [])
    files[f"{run_prefix}/declarations.json"] = (
        RunDeclarationsRecord(run_id=run_id).model_dump_json(indent=2).encode()
    )
    files[f"{run_prefix}/retained_results.json"] = (
        RunRetainedResultsRecord(run_id=run_id).model_dump_json(indent=2).encode()
    )
    files[AUDIT_MEMBER] = b""

    ctx = {
        "ws_id": ws_id,
        "exp_id": exp_id,
        "art_id": art_id,
        "board_id": board_id,
        "pub_id": pub_id,
    }
    if mutate_files is not None:
        mutate_files(files, ctx)

    members = [
        WorkspaceBundleMember(path=name, sha256=sha256_hex(content), bytes=len(content))
        for name, content in files.items()
    ]
    counts_kwargs: dict[str, int] = {
        "experiments": 1,
        "runs": 1,
        "vessels": 0,
        "sources": 0,
        "omitted_sources": 0,
        "audit_events": 0,
        "reports": 1,
        "artifacts": 2,
        "boards": 1,
        "effects_captures": 1,
    }
    if counts_override:
        counts_kwargs.update(counts_override)
    manifest = WorkspaceBundleManifest(
        generated_at=NOW,
        catalog_fingerprint="a" * 64,
        workspace=WorkspaceBundleWorkspaceRef(id=ws_id, name="Complete Lab"),
        counts=WorkspaceBundleCounts(**counts_kwargs),
        schemas=list(schemas),
        members=members,
        omitted_sources=[],
    )
    manifest_payload = manifest.model_dump(mode="json") | (manifest_overrides or {})
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
        archive.writestr(MANIFEST_MEMBER, json.dumps(manifest_payload, indent=2))
    return path


def test_complete_outputs_bundle_passes_verification(tmp_path):
    report = verify_workspace_bundle(_write_complete_outputs_bundle(tmp_path / "complete.zip"))
    assert report.ok is True, report.errors


@pytest.mark.parametrize(
    ("case", "expected_error"),
    [
        ("report_schema", "schema validation failed"),
        ("report_id", "report id does not match directory"),
        ("report_unknown_board", "references unknown board_id"),
        ("artifact_schema", "schema validation failed"),
        ("artifact_id", "artifact id does not match directory"),
        ("artifact_edge_count", "edge_count mismatch"),
        ("board_schema", "schema validation failed"),
        ("board_id", "board id does not match directory"),
        ("board_unknown_artifact", "references unknown artifact"),
        ("effects_schema", "schema validation failed"),
        ("effects_id", "experiment_id does not match directory"),
        ("effects_unknown_experiment", "references unknown experiment_id"),
        ("effects_unknown_pin", "completion pin references unknown capture"),
    ],
)
def test_complete_outputs_verifier_rejects_corrupt_members(tmp_path, case, expected_error):
    def mutate(files: dict[str, bytes], ctx: dict[str, Any]) -> None:
        pub_key = f"reports/{ctx['pub_id']}/report.json"
        art_key = f"artifacts/{ctx['art_id']}/artifact.json"
        board_key = f"boards/{ctx['board_id']}/board.json"
        eff_key = f"experiments/{ctx['exp_id']}/effects_captures.json"

        if case == "report_schema":
            doc = json.loads(files[pub_key])
            doc["unexpected"] = True
            files[pub_key] = json.dumps(doc).encode()
        elif case == "report_id":
            doc = json.loads(files[pub_key])
            doc["id"] = str(uuid4())
            files[pub_key] = json.dumps(doc).encode()
        elif case == "report_unknown_board":
            doc = json.loads(files[pub_key])
            doc["board_id"] = str(uuid4())
            files[pub_key] = json.dumps(doc).encode()
        elif case == "artifact_schema":
            doc = json.loads(files[art_key])
            doc.pop("kind")
            files[art_key] = json.dumps(doc).encode()
        elif case == "artifact_id":
            doc = json.loads(files[art_key])
            doc["id"] = str(uuid4())
            files[art_key] = json.dumps(doc).encode()
        elif case == "artifact_edge_count":
            doc = json.loads(files[art_key])
            doc["materializations"][0]["input_manifest"]["edge_count"] = 99
            files[art_key] = json.dumps(doc).encode()
        elif case == "board_schema":
            doc = json.loads(files[board_key])
            doc["unexpected"] = True
            files[board_key] = json.dumps(doc).encode()
        elif case == "board_id":
            doc = json.loads(files[board_key])
            doc["id"] = str(uuid4())
            files[board_key] = json.dumps(doc).encode()
        elif case == "board_unknown_artifact":
            doc = json.loads(files[board_key])
            doc["items"][0]["artifact_id"] = str(uuid4())
            files[board_key] = json.dumps(doc).encode()
        elif case == "effects_schema":
            doc = json.loads(files[eff_key])
            doc["unexpected"] = True
            files[eff_key] = json.dumps(doc).encode()
        elif case == "effects_id":
            doc = json.loads(files[eff_key])
            doc["experiment_id"] = str(uuid4())
            files[eff_key] = json.dumps(doc).encode()
        elif case == "effects_unknown_experiment":
            unknown_exp = uuid4()
            doc = json.loads(files.pop(eff_key))
            doc["experiment_id"] = str(unknown_exp)
            files[f"experiments/{unknown_exp}/effects_captures.json"] = json.dumps(doc).encode()
        elif case == "effects_unknown_pin":
            doc = json.loads(files[eff_key])
            doc["completion_pins"][0]["capture_id"] = str(uuid4())
            files[eff_key] = json.dumps(doc).encode()

    report = verify_workspace_bundle(
        _write_complete_outputs_bundle(tmp_path / f"{case}.zip", mutate_files=mutate)
    )
    assert report.ok is False
    assert any(expected_error in err for err in report.errors), report.errors


def test_verifier_reports_corrupt_compressed_member_without_crashing(tmp_path):
    archive_path = _write_complete_outputs_bundle(tmp_path / "corrupt-deflate.zip")
    with zipfile.ZipFile(archive_path, "r") as archive:
        target_info = next(
            info
            for info in archive.infolist()
            if info.filename != MANIFEST_MEMBER and info.compress_size > 16
        )
        header_offset = target_info.header_offset
        compress_size = target_info.compress_size

    raw = bytearray(archive_path.read_bytes())
    # Local file header is 30 bytes + filename + extra field; flip bytes inside the deflate stream.
    fname_len = int.from_bytes(raw[header_offset + 26 : header_offset + 28], "little")
    extra_len = int.from_bytes(raw[header_offset + 28 : header_offset + 30], "little")
    data_start = header_offset + 30 + fname_len + extra_len
    for idx in range(data_start, data_start + min(compress_size, 8)):
        raw[idx] ^= 0xFF
    corrupt_path = tmp_path / "corrupt-deflate-broken.zip"
    corrupt_path.write_bytes(bytes(raw))

    report = verify_workspace_bundle(corrupt_path)
    assert report.ok is False
    assert report.errors


def test_verifier_validates_samples_count_and_included_source_lineage(tmp_path):
    source_bytes = b"time_h,glucose\n0,1.0\n"
    source_sha = sha256_hex(source_bytes)
    run_id_box: list[str] = []

    def add_sample_and_source(files: dict[str, bytes], ctx: dict[str, Any]) -> None:
        run_prefix = next(
            path.removesuffix("/run.json")
            for path in files
            if path.startswith("runs/") and path.endswith("/run.json")
        )
        run_id_box.append(run_prefix.split("/")[1])
        files[f"{run_prefix}/samples.csv"] = _csv_bytes(
            SAMPLES_HEADER,
            [
                (
                    str(uuid4()),
                    "S-001",
                    "",
                    "12.0",
                    "",
                    "",
                    "",
                    "manual",
                    "manual",
                    "",
                    "",
                    "",
                    "",
                    "25.0",
                    "analytical_sample",
                    "{}",
                    "",
                    "[]",
                    NOW.isoformat(),
                )
            ],
        )
        files[f"{run_prefix}/sources/input.csv"] = source_bytes

    base_zip = _write_complete_outputs_bundle(
        tmp_path / "base-lineage.zip", mutate_files=add_sample_and_source
    )
    # _write_complete_outputs_bundle leaves counts.samples=0 and counts.sources=0, so the
    # verifier must flag both the sample count mismatch and unlisted source member.
    mismatch_report = verify_workspace_bundle(base_zip)
    assert mismatch_report.ok is False
    assert any("sample count does not match" in err for err in mismatch_report.errors)
    assert any("source member count does not match" in err for err in mismatch_report.errors)
    assert any("missing from manifest.included_sources" in err for err in mismatch_report.errors)

    # Rewrite manifest with matching counts and included_sources lineage -> passes.
    run_id = run_id_box[0]
    member_path = f"runs/{run_id}/sources/input.csv"
    valid_zip = tmp_path / "valid-lineage.zip"
    with zipfile.ZipFile(base_zip, "r") as src, zipfile.ZipFile(valid_zip, "w") as dst:
        manifest_doc = json.loads(src.read(MANIFEST_MEMBER))
        manifest_doc["counts"]["samples"] = 1
        manifest_doc["counts"]["sources"] = 1
        manifest_doc["included_sources"] = [
            WorkspaceBundleIncludedSource(
                run_id=run_id,
                data_source_id=uuid4(),
                member=member_path,
                filename="input.csv",
                source_type="csv_upload",
                checksum_sha256=source_sha,
                integrity="verified_sha256",
            ).model_dump(mode="json")
        ]
        for info in src.infolist():
            if info.filename == MANIFEST_MEMBER:
                continue
            dst.writestr(info, src.read(info.filename))
        dst.writestr(MANIFEST_MEMBER, json.dumps(manifest_doc, indent=2))

    ok_report = verify_workspace_bundle(valid_zip)
    assert ok_report.ok is True, ok_report.errors

    # Corrupt checksum_sha256 in included_sources -> verifier rejects.
    bad_sha_zip = tmp_path / "bad-source-sha.zip"
    with zipfile.ZipFile(valid_zip, "r") as src, zipfile.ZipFile(bad_sha_zip, "w") as dst:
        manifest_doc = json.loads(src.read(MANIFEST_MEMBER))
        manifest_doc["included_sources"][0]["checksum_sha256"] = "0" * 64
        for info in src.infolist():
            if info.filename == MANIFEST_MEMBER:
                continue
            dst.writestr(info, src.read(info.filename))
        dst.writestr(MANIFEST_MEMBER, json.dumps(manifest_doc, indent=2))

    bad_report = verify_workspace_bundle(bad_sha_zip)
    assert bad_report.ok is False
    assert any("included source checksum_sha256 mismatch" in err for err in bad_report.errors)

    # Contradictory integrity/checksum combinations -> verifier rejects both.
    for integrity, checksum in (("verified_sha256", None), ("unverified_source", source_sha)):
        contradiction_zip = tmp_path / f"contradiction-{integrity}.zip"
        with zipfile.ZipFile(valid_zip, "r") as src, zipfile.ZipFile(contradiction_zip, "w") as dst:
            manifest_doc = json.loads(src.read(MANIFEST_MEMBER))
            manifest_doc["included_sources"][0]["integrity"] = integrity
            manifest_doc["included_sources"][0]["checksum_sha256"] = checksum
            for info in src.infolist():
                if info.filename == MANIFEST_MEMBER:
                    continue
                dst.writestr(info, src.read(info.filename))
            dst.writestr(MANIFEST_MEMBER, json.dumps(manifest_doc, indent=2))
        contradiction_report = verify_workspace_bundle(contradiction_zip)
        assert contradiction_report.ok is False
        assert any("integrity/checksum mismatch" in err for err in contradiction_report.errors), (
            contradiction_report.errors
        )

    # Duplicate data_source_id across two source members -> verifier rejects.
    dup_source_zip = tmp_path / "dup-data-source.zip"
    second_member = f"runs/{run_id}/sources/input-2.csv"
    with zipfile.ZipFile(valid_zip, "r") as src, zipfile.ZipFile(dup_source_zip, "w") as dst:
        manifest_doc = json.loads(src.read(MANIFEST_MEMBER))
        first_inc = dict(manifest_doc["included_sources"][0])
        second_inc = {**first_inc, "member": second_member, "filename": "input-2.csv"}
        manifest_doc["included_sources"].append(second_inc)
        manifest_doc["counts"]["sources"] = 2
        manifest_doc["members"].append(
            {"path": second_member, "sha256": source_sha, "bytes": len(source_bytes)}
        )
        for info in src.infolist():
            if info.filename == MANIFEST_MEMBER:
                continue
            dst.writestr(info, src.read(info.filename))
        dst.writestr(second_member, source_bytes)
        dst.writestr(MANIFEST_MEMBER, json.dumps(manifest_doc, indent=2))
    dup_report = verify_workspace_bundle(dup_source_zip)
    assert dup_report.ok is False
    assert any("duplicate data_source_id" in err for err in dup_report.errors), dup_report.errors

    # Truncated samples.csv row -> verifier rejects instead of counting it.
    short_sample_zip = tmp_path / "short-sample-row.zip"
    bad_samples_bytes = _csv_bytes(SAMPLES_HEADER, [("only-one-cell",)])
    with zipfile.ZipFile(valid_zip, "r") as src, zipfile.ZipFile(short_sample_zip, "w") as dst:
        manifest_doc = json.loads(src.read(MANIFEST_MEMBER))
        samples_path = f"runs/{run_id}/samples.csv"
        for member in manifest_doc["members"]:
            if member["path"] == samples_path:
                member["sha256"] = sha256_hex(bad_samples_bytes)
                member["bytes"] = len(bad_samples_bytes)
        for info in src.infolist():
            if info.filename in (MANIFEST_MEMBER, samples_path):
                continue
            dst.writestr(info, src.read(info.filename))
        dst.writestr(samples_path, bad_samples_bytes)
        dst.writestr(MANIFEST_MEMBER, json.dumps(manifest_doc, indent=2))
    short_report = verify_workspace_bundle(short_sample_zip)
    assert short_report.ok is False
    assert any("expected 19 columns" in err for err in short_report.errors), short_report.errors
