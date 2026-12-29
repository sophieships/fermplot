"""Tests for the validation capability matrix, evidence pack builder, and release workflow."""

from __future__ import annotations

import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import build_release_evidence as evidence  # noqa: E402

pytestmark = [pytest.mark.tooling, pytest.mark.tooling_tree]

WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "release-evidence.yml"


def _write_junit(
    path: Path,
    *,
    cases: list[tuple[str, str]],
    failures: int = 0,
    errors: int = 0,
    skipped: int = 0,
) -> Path:
    body_lines = []
    for index, (classname, name) in enumerate(cases):
        if index < failures:
            body_lines.append(
                f'  <testcase classname="{classname}" name="{name}" time="0.01">'
                '<failure message="boom">assertion failed</failure></testcase>'
            )
        elif index < failures + errors:
            body_lines.append(
                f'  <testcase classname="{classname}" name="{name}" time="0.01">'
                '<error message="crash">runtime error</error></testcase>'
            )
        else:
            body_lines.append(f'  <testcase classname="{classname}" name="{name}" time="0.01" />')
    xml = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        f'<testsuite name="pytest" tests="{len(cases)}" failures="{failures}" '
        f'errors="{errors}" skipped="{skipped}" time="0.25">\n'
        + "\n".join(body_lines)
        + "\n</testsuite>\n"
    )
    path.write_text(xml, encoding="utf-8")
    return path


def _write_sample_inputs(tmp_path: Path) -> dict[str, Path]:
    unit_junit = _write_junit(
        tmp_path / "reference-unit.junit.xml",
        cases=[
            ("tests.test_scientific_methods", "test_sample_mean"),
            ("tests.test_study_effects_nist", "test_nist_linear_least_squares[Norris]"),
        ],
    )
    integration_junit = _write_junit(
        tmp_path / "reference-integration.junit.xml",
        cases=[
            ("tests.test_scientific_regression", "test_scientific_regression[case-1]"),
        ],
    )
    nist_junit = _write_junit(
        tmp_path / "nist-strd.junit.xml",
        cases=[
            ("tests.test_study_effects_nist", "test_nist_one_way_anova[SiRstv]"),
            ("tests.test_study_effects_nist", "test_nist_linear_least_squares[Longley]"),
        ],
    )
    lean_log = tmp_path / "lean-support-proof.log"
    lean_log.write_text("leanchecker ok\nreplayed closure, joint, deletion\n", encoding="utf-8")

    sbom = tmp_path / "sbom.cdx.json"
    sbom.write_text(
        json.dumps(
            {
                "bomFormat": "CycloneDX",
                "specVersion": "1.6",
                "components": [
                    {"name": "fastapi", "version": "0.165.1", "purl": "pkg:pypi/fastapi@0.165.1"},
                    {"name": "react", "version": "19.0.0", "purl": "pkg:npm/react@19.0.0"},
                ],
            }
        ),
        encoding="utf-8",
    )
    return {
        "unit": unit_junit,
        "integration": integration_junit,
        "nist": nist_junit,
        "lean": lean_log,
        "sbom": sbom,
    }


def test_capability_matrix_references_real_repo_files_and_published_standards() -> None:
    matrix = evidence.load_capability_matrix(REPO_ROOT)
    rows = matrix["capabilities"]

    assert 20 <= len(rows) <= 25
    seen_ids: set[str] = set()
    seen_prefixes: set[str] = set()
    missing_paths: list[str] = []

    statement = matrix["responsibility_statement"].lower()
    assert "not certified" in statement
    assert "deploying organization" in statement

    for row in rows:
        cap_id = row["id"]
        assert re.fullmatch(r"[A-Z]{3}-\d{2}", cap_id), f"Invalid capability ID: {cap_id!r}"
        assert cap_id not in seen_ids, f"Duplicate capability ID: {cap_id!r}"
        seen_ids.add(cap_id)
        seen_prefixes.add(cap_id.split("-")[0])

        assert row["domain"].strip()
        assert row["capability"].strip()
        assert row["scope_boundary"].strip()
        assert row["cfr_21_part_11"]
        assert row["pics_pi_041_1"]
        # Matrix keys to published 21 CFR Part 11 and PIC/S PI 041-1, never draft Annex 11 clauses.
        assert "annex 11" not in json.dumps(row).lower()

        for field in ("code_evidence", "contract_evidence", "test_evidence"):
            refs = row[field]
            assert isinstance(refs, list) and refs, f"{cap_id}.{field} must be non-empty"
            for ref in refs:
                file_rel = ref.split("::", 1)[0]
                target = REPO_ROOT / file_rel
                if not target.is_file() or target.stat().st_size == 0:
                    missing_paths.append(f"{cap_id}.{field}: {ref}")

    assert missing_paths == [], "Missing or empty evidence files:\n" + "\n".join(missing_paths)
    assert {"AUD", "INT", "EXP", "SCI", "SEC"}.issubset(seen_prefixes)


def test_build_and_verify_evidence_pack_end_to_end(tmp_path: Path) -> None:
    inputs = _write_sample_inputs(tmp_path)
    out_dir = tmp_path / "dist"

    archive_path = evidence.build_evidence_pack(
        repo_root=REPO_ROOT,
        ref="v0.6.0",
        output_dir=out_dir,
        reference_unit_junit=inputs["unit"],
        reference_integration_junit=inputs["integration"],
        nist_strd_junit=inputs["nist"],
        lean_replay_log=inputs["lean"],
        sbom_path=inputs["sbom"],
        generated_at_utc="2026-12-28T16:00:00Z",
    )

    assert archive_path.name == "fermplot-validation-evidence-v0.6.0.zip"
    sha_sidecar = out_dir / "fermplot-validation-evidence-v0.6.0.zip.sha256"
    assert sha_sidecar.is_file()
    sidecar_digest, sidecar_name = sha_sidecar.read_text(encoding="utf-8").strip().split("  ")
    assert sidecar_name == archive_path.name
    assert sidecar_digest == hashlib.sha256(archive_path.read_bytes()).hexdigest()

    verified_members = evidence.verify_evidence_zip(archive_path)
    assert "evidence/nist-strd.junit.xml" in verified_members

    with zipfile.ZipFile(archive_path, "r") as zf:
        metadata = json.loads(zf.read("release-metadata.json").decode("utf-8"))
        assert metadata["ref"] == "v0.6.0"
        assert metadata["data_generation"] is not None
        assert metadata["sbom"]["component_count"] == 2

        summary = json.loads(zf.read("evidence/reference-test-summary.json").decode("utf-8"))
        assert summary["totals"]["failures"] == 0
        assert summary["totals"]["errors"] == 0
        assert summary["totals"]["tests"] == 5

        responsibility = zf.read("RESPONSIBILITY.md").decode("utf-8")
        assert "not certified" in responsibility.lower()
        assert "deploying organization" in responsibility.lower()

        impact = zf.read("RELEASE_IMPACT.md").decode("utf-8")
        assert "v0.6.0" in impact
        assert "NIST StRD" in impact


def test_cli_build_and_verify_round_trip(tmp_path: Path) -> None:
    inputs = _write_sample_inputs(tmp_path)
    out_dir = tmp_path / "cli-dist"

    rc = evidence.main(
        [
            "--repo-root",
            str(REPO_ROOT),
            "--ref",
            "refs/tags/v0.6.0-rc1",
            "--output-dir",
            str(out_dir),
            "--reference-unit-junit",
            str(inputs["unit"]),
            "--reference-integration-junit",
            str(inputs["integration"]),
            "--nist-strd-junit",
            str(inputs["nist"]),
            "--lean-replay-log",
            str(inputs["lean"]),
            "--sbom",
            str(inputs["sbom"]),
        ]
    )
    assert rc == 0

    archive = out_dir / "fermplot-validation-evidence-v0.6.0-rc1.zip"
    assert archive.is_file()
    assert evidence.main(["--verify-zip", str(archive)]) == 0


def test_verify_evidence_zip_rejects_tampered_member_and_unlisted_member(tmp_path: Path) -> None:
    inputs = _write_sample_inputs(tmp_path)
    archive_path = evidence.build_evidence_pack(
        repo_root=REPO_ROOT,
        ref="v0.6.0",
        output_dir=tmp_path / "dist",
        reference_unit_junit=inputs["unit"],
        reference_integration_junit=inputs["integration"],
        lean_replay_log=inputs["lean"],
        sbom_path=inputs["sbom"],
    )

    tampered = tmp_path / "tampered.zip"
    with zipfile.ZipFile(archive_path, "r") as src, zipfile.ZipFile(tampered, "w") as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename == "RESPONSIBILITY.md":
                data += b"\ntampered\n"
            dst.writestr(item, data)

    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        evidence.verify_evidence_zip(tampered)

    unlisted = tmp_path / "unlisted.zip"
    with zipfile.ZipFile(archive_path, "r") as src, zipfile.ZipFile(unlisted, "w") as dst:
        for item in src.infolist():
            dst.writestr(item, src.read(item.filename))
        dst.writestr("extra.txt", b"surprise")

    with pytest.raises(ValueError, match="does not match archive members"):
        evidence.verify_evidence_zip(unlisted)


def test_build_evidence_pack_rejects_failing_tests_empty_lean_or_empty_sbom(tmp_path: Path) -> None:
    inputs = _write_sample_inputs(tmp_path)

    failing_junit = _write_junit(
        tmp_path / "failing.junit.xml",
        cases=[("tests.test_study_effects_nist", "test_nist_linear_least_squares[Filip]")],
        failures=1,
    )
    with pytest.raises(ValueError, match="not green"):
        evidence.build_evidence_pack(
            repo_root=REPO_ROOT,
            ref="v0.6.0",
            output_dir=tmp_path / "dist",
            reference_unit_junit=failing_junit,
            reference_integration_junit=inputs["integration"],
            lean_replay_log=inputs["lean"],
            sbom_path=inputs["sbom"],
        )

    empty_lean = tmp_path / "empty.log"
    empty_lean.write_text("   \n", encoding="utf-8")
    with pytest.raises(ValueError, match="empty"):
        evidence.build_evidence_pack(
            repo_root=REPO_ROOT,
            ref="v0.6.0",
            output_dir=tmp_path / "dist",
            reference_unit_junit=inputs["unit"],
            reference_integration_junit=inputs["integration"],
            lean_replay_log=empty_lean,
            sbom_path=inputs["sbom"],
        )

    empty_sbom = tmp_path / "empty-sbom.json"
    empty_sbom.write_text(
        json.dumps({"bomFormat": "CycloneDX", "components": []}), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="no components"):
        evidence.build_evidence_pack(
            repo_root=REPO_ROOT,
            ref="v0.6.0",
            output_dir=tmp_path / "dist",
            reference_unit_junit=inputs["unit"],
            reference_integration_junit=inputs["integration"],
            lean_replay_log=inputs["lean"],
            sbom_path=empty_sbom,
        )


def test_release_evidence_workflow_structure() -> None:
    workflow = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    # PyYAML 1.1 parses unquoted `on:` as boolean True.
    triggers = workflow.get("on") or workflow.get(True)
    assert "release" in triggers
    assert "published" in triggers["release"]["types"]
    assert "workflow_dispatch" in triggers

    evidence_job = workflow["jobs"]["evidence"]
    assert evidence_job["services"]["postgres"]["image"] == "postgres:16-alpine"

    steps = evidence_job["steps"]
    toolchain_steps = [s for s in steps if s.get("uses") == "./.github/actions/toolchain"]
    assert len(toolchain_steps) == 1
    assert toolchain_steps[0]["with"]["lean"] == "true"

    syft_step = next(s for s in steps if "SYFT_SHA256" in s.get("env", {}))
    assert re.fullmatch(r"[0-9a-f]{64}", syft_step["env"]["SYFT_SHA256"])
    assert "backend/uv.lock" in syft_step["run"]
    assert "frontend/bun.lock" in syft_step["run"]

    unit_step = next(s for s in steps if s.get("name") == "Run unit reference tests")
    assert "--ignore=tests/test_study_effects_nist.py" in unit_step["run"]

    upload_step = next(s for s in steps if s.get("name") == "Upload validation evidence artifact")
    assert "sanitized_ref" in upload_step["with"]["name"]

    attach_job = workflow["jobs"]["attach-release"]
    assert attach_job["permissions"]["contents"] == "write"
    download_step = next(
        s for s in attach_job["steps"] if s.get("name") == "Download validation evidence artifact"
    )
    assert "sanitized_ref" in download_step["with"]["name"]
    assert any("gh release upload" in step.get("run", "") for step in attach_job["steps"])
