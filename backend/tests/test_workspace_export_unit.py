"""Unit tests for Workspace Bundle export primitives and budget guards."""

from __future__ import annotations

import io
import json
import zipfile
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest

from app.core.digests import UTF8_COMPACT, canonical_bytes, sha256_hex
from app.db.database import ScientificReadUnavailable
from app.models.domain import Workspace
from app.portable.fermplot.closure_receipt import ClosureLedger, ClosureTerms
from app.portable.fermplot.workspace_bundle import (
    AUDIT_MEMBER,
    MANIFEST_MEMBER,
    WORKSPACE_MEMBER,
    verify_workspace_bundle,
)
from app.portable.fermplot.workspace_bundle_models import (
    CSV_MEMBER_HEADERS,
    RUN_BUNDLE_FORMAT_VERSION,
    WORKSPACE_BUNDLE_FORMAT_VERSION,
    WORKSPACE_BUNDLE_MAX_BYTES,
    RunClosureReceiptRecord,
    RunRetainedResultsRecord,
    WorkspaceBundleCounts,
    WorkspaceBundleManifest,
    WorkspaceBundleMember,
    WorkspaceBundleWorkspaceRef,
    WorkspaceCatalogSnapshot,
    WorkspaceInfo,
    WorkspaceMeta,
)
from app.portable.fermplot.workspace_bundle_schemas import bundle_json_schemas
from app.services.run_export import BundleTooLarge, _ChunkedBuffer
from app.services.run_export_sources import _unique_member
from app.services.workspace_export import (
    WORKSPACE_BUNDLE_PREPARATION_SECONDS,
    _HashedBudgetedMember,
    workspace_bundle_filename,
)


def test_hashed_budgeted_member_hashes_memoryview_without_copy():
    recorded: list[WorkspaceBundleMember] = []
    sink = io.BytesIO()
    budget = _ChunkedBuffer(
        max_bytes=WORKSPACE_BUNDLE_MAX_BYTES,
        preparation_seconds=WORKSPACE_BUNDLE_PREPARATION_SECONDS,
    )
    member = _HashedBudgetedMember(sink, budget, "runs/r1/timeseries.csv", recorded)

    payload = bytearray(b"series_key,variable_code,unit\ns1,glucose,g/L\n")
    view = memoryview(payload)
    written = member.write(view)
    written_bytes = sink.getvalue()
    member.close()

    assert written == len(payload)
    assert written_bytes == bytes(payload)
    assert len(recorded) == 1
    assert recorded[0].path == "runs/r1/timeseries.csv"
    assert recorded[0].bytes == len(payload)
    assert recorded[0].sha256 == sha256_hex(bytes(payload))


def test_chunked_buffer_enforces_256_mib_uncompressed_ceiling():
    budget = _ChunkedBuffer(
        max_bytes=WORKSPACE_BUNDLE_MAX_BYTES,
        preparation_seconds=WORKSPACE_BUNDLE_PREPARATION_SECONDS,
    )
    budget.consume_member(WORKSPACE_BUNDLE_MAX_BYTES)
    with pytest.raises(BundleTooLarge):
        budget.consume_member(1)


def test_chunked_buffer_enforces_preparation_wall_clock_ceiling(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr("app.services.run_export.monotonic", lambda: clock[0])
    budget = _ChunkedBuffer(
        max_bytes=WORKSPACE_BUNDLE_MAX_BYTES,
        preparation_seconds=WORKSPACE_BUNDLE_PREPARATION_SECONDS,
    )
    clock[0] = 129.5
    budget.check()

    clock[0] = 130.0
    with pytest.raises(ScientificReadUnavailable):
        budget.check()


def test_workspace_bundle_filename_sanitizes_slug():
    workspace = Workspace(
        id=UUID("12345678-1234-5678-1234-567812345678"),
        slug="My Lab / Q1!",
        name="My Lab",
    )
    assert workspace_bundle_filename(workspace) == "my-lab-q1-12345678-workspace.zip"


def test_source_member_name_sanitizes_colons_for_portable_verifier():
    used: set[str] = set()
    member = _unique_member(used, "bioreactor 2026-01-02 14:30.csv")
    assert ":" not in member
    assert member == "bioreactor 2026-01-02 14_30.csv"


def test_verify_workspace_bundle_accepts_complete_closure_ledger(tmp_path):
    ws_id = uuid4()
    run_id = uuid4()
    now = datetime(2026, 1, 2, 14, 30, tzinfo=timezone.utc)
    zero_digest = "0" * 64
    ledger = ClosureLedger(
        root_sha256=zero_digest,
        run_id=run_id,
        implementation_digest=zero_digest,
        evaluator_version=1,
        element="nitrogen",
        start_hours=0.0,
        end_hours=10.0,
        terms={
            "ammonia": ClosureTerms(
                start_mol=1.0,
                end_mol=0.02,
                delivered_mol=0.0,
                withdrawn_mol=0.98,
                removed_mol=0.0,
            )
        },
        oxygen_mol=0.0,
        in_mol=1.0,
        out_mol=0.98,
        accumulated_mol=0.02,
        unaccounted_mol=0.0,
        ratio=1.0,
    )
    retained = RunRetainedResultsRecord(
        run_id=run_id,
        analysis_runs=[],
        closure_receipts=[
            RunClosureReceiptRecord(
                analysis_run_id=uuid4(),
                analysis_result_id=uuid4(),
                ledger_digest=sha256_hex(
                    canonical_bytes(ledger.model_dump(mode="json"), UTF8_COMPACT)
                ),
                ledger=ledger,
            )
        ],
    )
    schemas = bundle_json_schemas()
    workspace_meta = WorkspaceMeta(
        workspace=WorkspaceInfo(
            id=ws_id,
            slug="closure-test",
            name="Closure Test",
            status="active",
            created_at=now,
            updated_at=now,
        ),
        vessels=[],
        catalog=WorkspaceCatalogSnapshot(measurement_types=[], units=[]),
    )
    run_prefix = f"runs/{run_id}"
    payloads: dict[str, bytes] = {
        path: json.dumps(doc, sort_keys=True).encode("utf-8") for path, doc in schemas.items()
    }
    payloads[WORKSPACE_MEMBER] = workspace_meta.model_dump_json().encode("utf-8")
    payloads[f"{run_prefix}/run.json"] = json.dumps({"id": str(run_id)}).encode("utf-8")
    payloads[f"{run_prefix}/curation_actions.json"] = b"[]"
    for member_name, header in CSV_MEMBER_HEADERS.items():
        payloads[f"{run_prefix}/{member_name}"] = (",".join(header) + "\r\n").encode("utf-8")
    payloads[f"{run_prefix}/declarations.json"] = json.dumps(
        {
            "run_id": str(run_id),
            "calibrations": [],
            "opening_amounts": [],
            "solutions": [],
        }
    ).encode("utf-8")
    payloads[f"{run_prefix}/retained_results.json"] = retained.model_dump_json().encode("utf-8")
    payloads[AUDIT_MEMBER] = b""

    members = [
        WorkspaceBundleMember(path=path, sha256=sha256_hex(data), bytes=len(data))
        for path, data in payloads.items()
    ]
    manifest = WorkspaceBundleManifest(
        bundle_format_version=WORKSPACE_BUNDLE_FORMAT_VERSION,
        run_bundle_format_version=RUN_BUNDLE_FORMAT_VERSION,
        generated_at=now,
        catalog_fingerprint="fp-test",
        workspace=WorkspaceBundleWorkspaceRef(id=ws_id, name="Closure Test"),
        counts=WorkspaceBundleCounts(
            experiments=0, runs=1, vessels=0, sources=0, omitted_sources=0, audit_events=0
        ),
        schemas=list(schemas),
        members=members,
        omitted_sources=[],
    )
    bundle_path = tmp_path / "closure-workspace.zip"
    with zipfile.ZipFile(bundle_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path, data in payloads.items():
            archive.writestr(path, data)
        archive.writestr(MANIFEST_MEMBER, manifest.model_dump_json().encode("utf-8"))

    report = verify_workspace_bundle(bundle_path)
    assert report.ok is True, report.errors
    assert report.verified_members == len(payloads)
