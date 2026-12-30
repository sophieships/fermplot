#!/usr/bin/env python3
"""Assemble and verify a per-release fermPlot validation evidence archive.

Bundles published methods/architecture docs, OpenAPI and route-permission contracts,
the capability matrix, @pytest.mark.reference + NIST StRD test reports, Lean proof
replay logs, a lockfile SBOM, release impact notes, and a plain responsibility
statement into ``fermplot-validation-evidence-<ref>.zip`` with ``MANIFEST.sha256``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import zipfile
from dataclasses import asdict
from pathlib import Path
from typing import Any

from release_evidence_reports import (
    collect_release_metadata,
    parse_junit_report,
    render_capability_matrix_md,
    render_readme_md,
    render_reference_summary_md,
    render_release_impact_md,
    render_responsibility_md,
    validate_sbom,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
CAPABILITY_MATRIX_PATH = "docs/contracts/validation-capability-matrix.json"
STATIC_BUNDLE_FILES: tuple[str, ...] = (
    "docs/scientific-methods.md",
    "docs/statistical-methods.md",
    "docs/architecture.md",
    "docs/contracts/fixtures/golden/openapi.json",
    "docs/contracts/workspace-route-permissions.json",
    CAPABILITY_MATRIX_PATH,
)
MANIFEST_MEMBER = "MANIFEST.sha256"
REQUIRED_ARCHIVE_MEMBERS: frozenset[str] = frozenset(
    (
        *STATIC_BUNDLE_FILES,
        "README.md",
        "RESPONSIBILITY.md",
        "RELEASE_IMPACT.md",
        "CAPABILITY_MATRIX.md",
        "release-metadata.json",
        "evidence/reference-unit.junit.xml",
        "evidence/reference-integration.junit.xml",
        "evidence/reference-test-summary.json",
        "evidence/reference-test-summary.md",
        "evidence/lean-support-proof.log",
        "evidence/sbom.cdx.json",
    )
)

_MANIFEST_LINE_RE = re.compile(r"^([0-9a-f]{64})  (.+)$")
_FIXED_ZIP_TIME = (2026, 1, 1, 0, 0, 0)


def load_capability_matrix(repo_root: Path) -> dict[str, Any]:
    """Load and validate the capability matrix JSON structure."""
    path = repo_root / CAPABILITY_MATRIX_PATH
    if not path.is_file():
        raise ValueError(f"Capability matrix not found: {path}")
    matrix = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(matrix, dict) or not isinstance(matrix.get("capabilities"), list):
        raise ValueError(f"Capability matrix {path} must define a 'capabilities' list")
    statement = matrix.get("responsibility_statement")
    if not isinstance(statement, str) or not statement.strip():
        raise ValueError(f"Capability matrix {path} must define responsibility_statement")
    return matrix


def _json_bytes(data: Any) -> bytes:
    return (json.dumps(data, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _write_zip_member(archive: zipfile.ZipFile, member: str, payload: bytes) -> None:
    info = zipfile.ZipInfo(filename=member, date_time=_FIXED_ZIP_TIME)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o644 << 16
    archive.writestr(info, payload)


def build_evidence_pack(
    *,
    repo_root: Path,
    ref: str,
    output_dir: Path,
    reference_unit_junit: Path,
    reference_integration_junit: Path,
    lean_replay_log: Path,
    sbom_path: Path,
    nist_strd_junit: Path | None = None,
    commit_sha: str | None = None,
    previous_tag: str | None = None,
    generated_at_utc: str | None = None,
    write_archive_sha256: bool = True,
) -> Path:
    """Assemble ``fermplot-validation-evidence-<ref>.zip`` with verified ``MANIFEST.sha256``."""
    matrix = load_capability_matrix(repo_root)
    metadata = collect_release_metadata(
        repo_root,
        ref=ref,
        commit_sha=commit_sha,
        previous_tag=previous_tag,
        generated_at_utc=generated_at_utc,
    )
    suites = [
        parse_junit_report(
            reference_unit_junit,
            suite_name="Reference unit tests",
            source_member="evidence/reference-unit.junit.xml",
        ),
        parse_junit_report(
            reference_integration_junit,
            suite_name="Reference integration tests",
            source_member="evidence/reference-integration.junit.xml",
        ),
    ]
    if nist_strd_junit is not None:
        nist_summary = parse_junit_report(
            nist_strd_junit,
            suite_name="NIST StRD reference tests",
            source_member="evidence/nist-strd.junit.xml",
        )
        if nist_summary.nist_strd_cases <= 0:
            raise ValueError(
                f"NIST StRD JUnit report {nist_strd_junit} has no executed passing NIST StRD cases"
            )
        suites.append(nist_summary)
    elif sum(suite.nist_strd_cases for suite in suites) <= 0:
        raise ValueError("Reference JUnit reports have no executed passing NIST StRD cases")

    if not lean_replay_log.is_file():
        raise ValueError(f"Lean replay log does not exist: {lean_replay_log}")
    lean_bytes = lean_replay_log.read_bytes()
    if not lean_bytes.strip():
        raise ValueError(f"Lean replay log is empty: {lean_replay_log}")
    sbom_summary = validate_sbom(sbom_path)

    members: dict[str, bytes] = {}
    for rel_path in STATIC_BUNDLE_FILES:
        source = repo_root / rel_path
        if not source.is_file():
            raise ValueError(f"Required repository document missing: {source}")
        members[rel_path] = source.read_bytes()

    members["evidence/reference-unit.junit.xml"] = reference_unit_junit.read_bytes()
    members["evidence/reference-integration.junit.xml"] = reference_integration_junit.read_bytes()
    if nist_strd_junit is not None:
        members["evidence/nist-strd.junit.xml"] = nist_strd_junit.read_bytes()
    members["evidence/lean-support-proof.log"] = lean_bytes
    members["evidence/sbom.cdx.json"] = sbom_path.read_bytes()
    members["evidence/reference-test-summary.json"] = _json_bytes(
        {
            "ref": metadata.ref,
            "commit_sha": metadata.commit_sha,
            "suites": [asdict(suite) for suite in suites],
            "totals": {
                "tests": sum(suite.tests for suite in suites),
                "passed": sum(suite.passed for suite in suites),
                "failures": sum(suite.failures for suite in suites),
                "errors": sum(suite.errors for suite in suites),
                "skipped": sum(suite.skipped for suite in suites),
            },
        }
    )
    members["evidence/reference-test-summary.md"] = render_reference_summary_md(suites).encode()
    members["release-metadata.json"] = _json_bytes({**asdict(metadata), "sbom": sbom_summary})
    members["RESPONSIBILITY.md"] = render_responsibility_md(
        matrix["responsibility_statement"]
    ).encode()
    members["RELEASE_IMPACT.md"] = render_release_impact_md(metadata, sbom_summary, suites).encode()
    members["CAPABILITY_MATRIX.md"] = render_capability_matrix_md(matrix).encode()
    members["README.md"] = render_readme_md(
        metadata, [*members.keys(), "README.md"], manifest_member=MANIFEST_MEMBER
    ).encode()

    manifest_bytes = (
        "\n".join(
            f"{hashlib.sha256(members[name]).hexdigest()}  {name}" for name in sorted(members)
        )
        + "\n"
    ).encode()

    output_dir.mkdir(parents=True, exist_ok=True)
    archive_path = output_dir / f"fermplot-validation-evidence-{metadata.sanitized_ref}.zip"
    with zipfile.ZipFile(archive_path, mode="w") as archive:
        for name in sorted(members):
            _write_zip_member(archive, name, members[name])
        _write_zip_member(archive, MANIFEST_MEMBER, manifest_bytes)

    if write_archive_sha256:
        digest = hashlib.sha256(archive_path.read_bytes()).hexdigest()
        archive_path.with_name(f"{archive_path.name}.sha256").write_text(
            f"{digest}  {archive_path.name}\n", encoding="utf-8"
        )
    return archive_path


def verify_evidence_zip(zip_path: Path) -> list[str]:
    """Verify every archive member against ``MANIFEST.sha256`` and required membership."""
    if not zip_path.is_file():
        raise ValueError(f"Evidence archive does not exist: {zip_path}")
    with zipfile.ZipFile(zip_path, mode="r") as archive:
        names = archive.namelist()
        if len(names) != len(set(names)):
            raise ValueError(f"Duplicate entries found in {zip_path}")
        if MANIFEST_MEMBER not in names:
            raise ValueError(f"{MANIFEST_MEMBER} is missing from {zip_path}")

        expected_hashes: dict[str, str] = {}
        for line_no, line in enumerate(
            archive.read(MANIFEST_MEMBER).decode("utf-8").splitlines(), start=1
        ):
            match = _MANIFEST_LINE_RE.fullmatch(line)
            if not match:
                raise ValueError(f"{MANIFEST_MEMBER}:{line_no}: malformed line {line!r}")
            digest, member = match.group(1), match.group(2)
            if member in expected_hashes:
                raise ValueError(f"{MANIFEST_MEMBER}:{line_no}: duplicate member {member!r}")
            expected_hashes[member] = digest

        actual_members = set(names) - {MANIFEST_MEMBER}
        if actual_members != set(expected_hashes):
            missing = sorted(set(expected_hashes) - actual_members)
            unlisted = sorted(actual_members - set(expected_hashes))
            raise ValueError(
                f"{MANIFEST_MEMBER} does not match archive members "
                f"(missing={missing}, unlisted={unlisted})"
            )
        missing_required = sorted(REQUIRED_ARCHIVE_MEMBERS - actual_members)
        if missing_required:
            raise ValueError(f"Archive missing required members: {missing_required}")

        for member in sorted(actual_members):
            payload = archive.read(member)
            if not payload:
                raise ValueError(f"Archive member {member!r} is empty")
            actual_digest = hashlib.sha256(payload).hexdigest()
            if actual_digest != expected_hashes[member]:
                raise ValueError(
                    f"SHA-256 mismatch for {member!r}: "
                    f"expected {expected_hashes[member]}, got {actual_digest}"
                )
        return sorted(actual_members)


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--verify-zip", type=Path, help="Verify an evidence ZIP and exit.")
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    parser.add_argument("--ref", help="Release tag or Git ref name (e.g. v0.6.0).")
    parser.add_argument("--output-dir", type=Path, default=Path("dist"))
    parser.add_argument("--reference-unit-junit", type=Path)
    parser.add_argument("--reference-integration-junit", type=Path)
    parser.add_argument("--nist-strd-junit", type=Path)
    parser.add_argument("--lean-replay-log", type=Path)
    parser.add_argument("--sbom", type=Path)
    parser.add_argument("--commit-sha")
    parser.add_argument("--previous-tag")
    parser.add_argument("--no-archive-sha256", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """CLI entry point to assemble or verify a validation evidence archive."""
    args = _parse_args(argv)
    try:
        if args.verify_zip is not None:
            verified = verify_evidence_zip(args.verify_zip)
            print(f"Verified {len(verified)} members in {args.verify_zip}")
            return 0
        required = (
            ("--ref", args.ref),
            ("--reference-unit-junit", args.reference_unit_junit),
            ("--reference-integration-junit", args.reference_integration_junit),
            ("--lean-replay-log", args.lean_replay_log),
            ("--sbom", args.sbom),
        )
        missing = [flag for flag, val in required if val is None]
        if missing:
            raise ValueError(f"Missing required argument(s): {', '.join(missing)}")
        archive_path = build_evidence_pack(
            repo_root=args.repo_root.resolve(),
            ref=args.ref,
            output_dir=args.output_dir.resolve(),
            reference_unit_junit=args.reference_unit_junit.resolve(),
            reference_integration_junit=args.reference_integration_junit.resolve(),
            nist_strd_junit=args.nist_strd_junit.resolve() if args.nist_strd_junit else None,
            lean_replay_log=args.lean_replay_log.resolve(),
            sbom_path=args.sbom.resolve(),
            commit_sha=args.commit_sha,
            previous_tag=args.previous_tag,
            write_archive_sha256=not args.no_archive_sha256,
        )
        verified = verify_evidence_zip(archive_path)
        print(f"Built and verified {archive_path} ({len(verified)} members)")
        return 0
    except ValueError as error:
        print(f"build_release_evidence: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
