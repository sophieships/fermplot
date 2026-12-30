"""Parse verification inputs, collect release metadata, and render evidence Markdown."""

from __future__ import annotations

import json
import re
import subprocess
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_SAFE_REF_RE = re.compile(r"[^A-Za-z0-9._-]+")
_DATA_GEN_RE = re.compile(r"^DATA_GENERATION\s*=\s*(\d+)\s*$", re.MULTILINE)


@dataclass(frozen=True)
class JUnitSuiteSummary:
    """Aggregated testcase outcomes parsed from one JUnit XML report.

    Attributes:
        nist_strd_cases: NIST StRD testcases that executed and passed; skipped ones do not count.
    """

    name: str
    source_member: str
    tests: int
    failures: int
    errors: int
    skipped: int
    passed: int
    time_seconds: float
    nist_strd_cases: int


@dataclass(frozen=True)
class ReleaseMetadata:
    """Release identification and migration impact summary."""

    ref: str
    sanitized_ref: str
    commit_sha: str
    commit_timestamp: str | None
    previous_tag: str | None
    commits_since_previous_tag: int | None
    data_generation: int | None
    alembic_head_migration: str | None
    migrations_since_previous_tag: tuple[str, ...]
    generated_at_utc: str


def sanitize_ref(ref: str) -> str:
    """Return a filesystem-safe release identifier derived from a Git ref."""
    cleaned = ref.strip().removeprefix("refs/tags/").removeprefix("refs/heads/")
    cleaned = _SAFE_REF_RE.sub("-", cleaned).strip(".-")
    if not cleaned:
        raise ValueError(f"Release ref {ref!r} produced an empty archive identifier")
    return cleaned


def _check_suites(root: ET.Element, path: Path) -> None:
    """Reject suite-level failures and contradictory counters once every testcase is green."""
    suites = [element for element in root.iter() if element.tag in {"testsuite", "testsuites"}]
    for suite in suites:
        for tag in ("failure", "error"):
            if suite.find(tag) is not None:
                raise ValueError(
                    f"JUnit report {path} is not green: suite {suite.get('name', '')!r} "
                    f"records a suite-level <{tag}>"
                )
    for suite in suites:
        expected_counts = {
            "tests": sum(1 for _ in suite.iter("testcase")),
            "failures": 0,
            "errors": 0,
            "skipped": sum(1 for _ in suite.iter("skipped")),
        }
        for counter, expected in expected_counts.items():
            if suite.tag == "testsuites" and counter not in suite.attrib:
                continue
            label = f"JUnit report {path} suite {suite.get('name', '')!r}"
            try:
                declared = int(suite.get(counter, "0"))
            except ValueError as error:
                raise ValueError(
                    f"{label} has a non-integer counter: {counter}={suite.get(counter)!r}"
                ) from error
            # pytest counts each passing subtest in `tests` but writes one <testcase> for them
            # all, so requiring equality would reject genuine reference reports.
            consistent = declared >= expected if counter == "tests" else declared == expected
            if not consistent:
                raise ValueError(
                    f"{label} has contradictory counters: {counter}="
                    f"{suite.get(counter, 'missing')} but its elements record {expected}"
                )


def _is_nist_strd_case(case: ET.Element) -> bool:
    return any("test_study_effects_nist" in case.get(key, "") for key in ("classname", "file"))


def parse_junit_report(path: Path, *, suite_name: str, source_member: str) -> JUnitSuiteSummary:
    """Parse a JUnit XML file and reject empty, failing, or self-contradictory reports."""
    if not path.is_file():
        raise ValueError(f"JUnit report does not exist: {path}")
    try:
        root = ET.fromstring(path.read_text(encoding="utf-8"))
    except ET.ParseError as error:
        raise ValueError(f"Malformed JUnit XML in {path}: {error}") from error

    if root.tag == "testsuite":
        suites = [root]
    elif root.tag == "testsuites":
        suites = list(root.findall("testsuite"))
    else:
        raise ValueError(f"Unexpected JUnit root element <{root.tag}> in {path}")

    cases = list(root.iter("testcase"))
    failures = sum(case.find("failure") is not None for case in cases)
    errors = sum(case.find("error") is not None for case in cases)
    if failures or errors:
        failed_names = [
            f"{case.get('classname', '')}::{case.get('name', '')}"
            for case in cases
            if case.find("failure") is not None or case.find("error") is not None
        ]
        raise ValueError(
            f"JUnit report {path} is not green ({failures} failure(s), {errors} error(s)): "
            f"{', '.join(failed_names[:5])}"
        )
    _check_suites(root, path)
    if not cases:
        raise ValueError(f"JUnit report {path} recorded zero tests")

    passed_cases = [case for case in cases if case.find("skipped") is None]
    return JUnitSuiteSummary(
        name=suite_name,
        source_member=source_member,
        tests=len(cases),
        failures=failures,
        errors=errors,
        skipped=len(cases) - len(passed_cases),
        passed=len(passed_cases),
        time_seconds=round(sum(float(suite.get("time") or 0.0) for suite in suites), 3),
        nist_strd_cases=sum(_is_nist_strd_case(case) for case in passed_cases),
    )


def validate_sbom(path: Path) -> dict[str, Any]:
    """Validate that the SBOM is readable JSON with enumerated components."""
    if not path.is_file():
        raise ValueError(f"SBOM file does not exist: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise ValueError(f"SBOM {path} is not valid JSON: {error}") from error
    if not isinstance(payload, dict):
        raise ValueError(f"SBOM {path} must be a JSON object")
    items = payload.get("components")
    if not isinstance(items, list):
        items = payload.get("packages")
    if not isinstance(items, list) or not items:
        raise ValueError(f"SBOM {path} contains no components or packages")
    return {
        "bom_format": payload.get("bomFormat") or payload.get("spdxVersion") or "unknown",
        "spec_version": payload.get("specVersion") or "",
        "component_count": len(items),
    }


def _run_git(repo_root: Path, *args: str) -> str | None:
    result = subprocess.run(
        ["git", *args], cwd=repo_root, check=False, capture_output=True, text=True
    )
    return result.stdout.strip() if result.returncode == 0 else None


def collect_release_metadata(
    repo_root: Path,
    *,
    ref: str,
    commit_sha: str | None = None,
    previous_tag: str | None = None,
    generated_at_utc: str | None = None,
) -> ReleaseMetadata:
    """Collect commit, tag, DATA_GENERATION, and Alembic migration impact metadata."""
    resolved_sha = commit_sha or _run_git(repo_root, "rev-parse", "HEAD") or "unknown"
    commit_ts = (
        _run_git(repo_root, "show", "-s", "--format=%cI", resolved_sha)
        if resolved_sha != "unknown"
        else None
    )
    prev = previous_tag
    if prev is None and resolved_sha != "unknown":
        prev = _run_git(
            repo_root, "describe", "--tags", "--abbrev=0", "--match", "v*", f"{resolved_sha}^"
        )
    commit_count: int | None = None
    migrations_since: tuple[str, ...] = ()
    if prev and resolved_sha != "unknown":
        count_text = _run_git(repo_root, "rev-list", "--count", f"{prev}..{resolved_sha}")
        if count_text is not None and count_text.isdigit():
            commit_count = int(count_text)
        diff_text = _run_git(
            repo_root,
            "diff",
            "--name-only",
            "--diff-filter=A",
            f"{prev}..{resolved_sha}",
            "--",
            "backend/alembic/versions/",
        )
        if diff_text:
            migrations_since = tuple(sorted(line for line in diff_text.splitlines() if line))

    data_gen_file = repo_root / "backend" / "app" / "core" / "data_generation.py"
    data_gen_match = (
        _DATA_GEN_RE.search(data_gen_file.read_text(encoding="utf-8"))
        if data_gen_file.is_file()
        else None
    )
    versions_dir = repo_root / "backend" / "alembic" / "versions"
    alembic_files = (
        sorted(f.name for f in versions_dir.glob("*.py") if f.is_file() and f.name != "__init__.py")
        if versions_dir.is_dir()
        else []
    )

    return ReleaseMetadata(
        ref=ref,
        sanitized_ref=sanitize_ref(ref),
        commit_sha=resolved_sha,
        commit_timestamp=commit_ts,
        previous_tag=prev,
        commits_since_previous_tag=commit_count,
        data_generation=int(data_gen_match.group(1)) if data_gen_match else None,
        alembic_head_migration=alembic_files[-1] if alembic_files else None,
        migrations_since_previous_tag=migrations_since,
        generated_at_utc=generated_at_utc or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    )


def render_responsibility_md(statement: str) -> str:
    """Render the plain software vs. deploying-organization responsibility statement."""
    return (
        f"# Responsibility Statement\n\n{statement}\n\n"
        "## Scope of this evidence pack\n\n"
        "- Captures automated build-time verification outputs for the referenced revision.\n"
        "- Does not constitute third-party certification, regulatory approval, or a substitute\n"
        "  for site-specific IQ/OQ/PQ qualification or operational procedures.\n"
        "- Security fixes ship on the single latest-release line documented in `SECURITY.md`.\n"
    )


def _render_suite_table(suites: list[JUnitSuiteSummary], *, include_source: bool) -> list[str]:
    if include_source:
        rows = [
            "| Suite | Source XML | Tests | Passed | Skipped | NIST StRD passed | Duration (s) |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
        ]
        for suite in suites:
            rows.append(
                f"| {suite.name} | `{suite.source_member}` | {suite.tests} | {suite.passed} "
                f"| {suite.skipped} | {suite.nist_strd_cases} | {suite.time_seconds:.3f} |"
            )
        return rows
    rows = [
        "| Suite | Tests | Passed | Skipped | NIST StRD passed | Duration (s) |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for suite in suites:
        rows.append(
            f"| {suite.name} | {suite.tests} | {suite.passed} | {suite.skipped} "
            f"| {suite.nist_strd_cases} | {suite.time_seconds:.3f} |"
        )
    return rows


def render_release_impact_md(
    metadata: ReleaseMetadata,
    sbom_summary: dict[str, Any],
    suites: list[JUnitSuiteSummary],
) -> str:
    """Render human-readable release metadata, migration list, and test summary."""
    lines = [
        f"# Release Impact Notes — {metadata.ref}",
        "",
        f"- **Release ref:** `{metadata.ref}`",
        f"- **Commit SHA:** `{metadata.commit_sha}`",
        f"- **Evidence assembled (UTC):** `{metadata.generated_at_utc}`",
    ]
    if metadata.commit_timestamp:
        lines.append(f"- **Commit timestamp:** `{metadata.commit_timestamp}`")
    prev_note = (
        f"`{metadata.previous_tag}` ({metadata.commits_since_previous_tag} commits)"
        if metadata.previous_tag and metadata.commits_since_previous_tag is not None
        else (f"`{metadata.previous_tag}`" if metadata.previous_tag else "none detected")
    )
    lines.append(f"- **Previous release tag:** {prev_note}")
    if metadata.data_generation is not None:
        lines.append(f"- **DATA_GENERATION:** `{metadata.data_generation}`")
    if metadata.alembic_head_migration:
        lines.append(f"- **Latest Alembic migration:** `{metadata.alembic_head_migration}`")
    lines.append(
        f"- **SBOM:** `{sbom_summary['bom_format']}` ({sbom_summary['component_count']} components)"
    )
    lines.extend(["", "## Database migrations since previous release", ""])
    if metadata.migrations_since_previous_tag:
        lines.extend(f"- `{path}`" for path in metadata.migrations_since_previous_tag)
    else:
        lines.append("- None detected in the revision range.")
    lines.extend(
        ["", "## Verification summary", "", *_render_suite_table(suites, include_source=False), ""]
    )
    return "\n".join(lines)


def render_capability_matrix_md(matrix: dict[str, Any]) -> str:
    """Render the JSON capability matrix as a reviewable Markdown table."""
    lines = ["# Validation Capability Matrix", "", matrix["responsibility_statement"], ""]
    for key, label in matrix.get("regulatory_references", {}).items():
        lines.append(f"- **`{key}`:** {label}")
    lines.extend(
        [
            "",
            "| ID | Domain | Capability | 21 CFR Part 11 | PIC/S PI 041-1 | Scope boundary |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
    )
    for row in matrix["capabilities"]:
        cfr = "; ".join(row["cfr_21_part_11"])
        pics = "; ".join(row["pics_pi_041_1"])
        lines.append(
            f"| `{row['id']}` | {row['domain']} | {row['capability']} "
            f"| {cfr} | {pics} | {row['scope_boundary']} |"
        )
    lines.append("")
    return "\n".join(lines)


def render_reference_summary_md(suites: list[JUnitSuiteSummary]) -> str:
    """Render the concise reference and NIST StRD suite summary."""
    total_tests = sum(suite.tests for suite in suites)
    total_passed = sum(suite.passed for suite in suites)
    total_skipped = sum(suite.skipped for suite in suites)
    summary_line = (
        f"All {len(suites)} reference suite(s) passed with zero failures and zero errors "
        f"({total_passed}/{total_tests} passed, {total_skipped} skipped)."
    )
    return "\n".join(
        [
            "# Reference and NIST StRD Test Summary",
            "",
            summary_line,
            "",
            *_render_suite_table(suites, include_source=True),
            "",
        ]
    )


def render_readme_md(
    metadata: ReleaseMetadata, member_names: list[str], *, manifest_member: str
) -> str:
    """Render the archive root README indexing all bundled files and checksum check."""
    lines = [
        f"# fermPlot Validation Evidence Pack — {metadata.ref}",
        "",
        f"Automated build-time verification evidence for revision `{metadata.commit_sha}`.",
        "See `RESPONSIBILITY.md` for software vs. deploying-organization boundaries.",
        "",
        "## Integrity verification",
        "",
        "```bash",
        f"sha256sum -c {manifest_member}",
        "```",
        "",
        "## Archive contents",
        "",
        *(f"- `{name}`" for name in sorted(member_names)),
        f"- `{manifest_member}`",
        "",
    ]
    return "\n".join(lines)
