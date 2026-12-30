"""Write reviewable drift evidence and verify the complete current invocation."""

import hashlib
import json
import os
import platform
import re
import subprocess
import sys
from pathlib import Path

from tests.scientific_regression.profile import BACKEND, FIXTURES, load_profile


def output_root():
    return Path(
        os.environ.get("SCIENTIFIC_REGRESSION_OUTPUT", BACKEND.parent / ".scientific-regression")
    ).resolve()


def invocation():
    token = os.environ["SCIENTIFIC_REGRESSION_INVOCATION"]
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", token) is None:
        raise ValueError("invalid scientific regression invocation")
    return token


def profile_digest():
    return hashlib.sha256((FIXTURES / "profile.json").read_bytes()).hexdigest()


def invocation_manifest():
    return {"invocation": invocation(), "profile_sha256": profile_digest()}


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n")


def candidate_directory():
    configured = os.environ.get("SCIENTIFIC_REGRESSION_CANDIDATE")
    if not configured:
        return None
    root = Path(configured).resolve()
    if root == FIXTURES or FIXTURES in root.parents:
        raise ValueError("candidate output cannot overwrite tracked expectations")
    if root == output_root():
        raise ValueError("candidate and actual output directories must be distinct")
    return root / invocation()


def prepare():
    root = output_root()
    if root == FIXTURES or FIXTURES in root.parents:
        raise ValueError("report output cannot overwrite tracked expectations")
    root.mkdir(parents=True, exist_ok=True)
    directory = root / invocation()
    directory.mkdir()
    manifest = invocation_manifest()
    write_json(directory / "invocation.json", manifest)
    write_json(root / "current.json", manifest)
    candidate = candidate_directory()
    if candidate is not None:
        candidate.parent.mkdir(parents=True, exist_ok=True)
        candidate.mkdir()
        write_json(candidate / "invocation.json", manifest)
    return directory


def current():
    directory = output_root() / invocation()
    assert json.loads((directory / "invocation.json").read_text()) == invocation_manifest()
    return directory


def differences(expected, actual, path=""):
    if type(expected) is not type(actual):
        return [(path, expected, actual)]
    if isinstance(expected, dict):
        changed = []
        for key in sorted(expected.keys() | actual.keys()):
            child = f"{path}.{key}" if path else key
            if key not in expected or key not in actual:
                changed.append((child, expected.get(key, "<absent>"), actual.get(key, "<absent>")))
            else:
                changed.extend(differences(expected[key], actual[key], child))
        return changed
    if isinstance(expected, list):
        if len(expected) != len(actual):
            return [(path, expected, actual)]
        return [
            difference
            for index, (left, right) in enumerate(zip(expected, actual, strict=True))
            for difference in differences(left, right, f"{path}[{index}]")
        ]
    return [] if expected == actual else [(path, expected, actual)]


def numeric_delta(path, before, after):
    if path.endswith("hexadecimal") and isinstance(before, str) and isinstance(after, str):
        left, right = float.fromhex(before), float.fromhex(after)
        relative = "undefined (zero baseline)" if left == 0 else str(abs(right - left) / abs(left))
        return f"; decimal {left!r} → {right!r}; absolute delta {abs(right - left)!r}; relative delta {relative}"
    return ""


def change_group(path):
    if any(field in path for field in ("accounting", "exclusions", "quality_flags", "warnings")):
        return "Accounting and quality"
    if any(field in path for field in ("outcome", "reason")):
        return "Outcome"
    if any(
        field in path
        for field in (
            "origin_ids",
            "acquisition",
            "window",
            "time_hours",
            "distance_hours",
            "tie_count",
            "retained_sources",
        )
    ):
        return "Selection and provenance"
    if ".value" in path:
        return "Numeric value"
    return "Input and context"


def render_diff(case_key, changes):
    lines = [
        f"# Scientific regression: {case_key}",
        "",
        f"{len(changes)} changed fields." if changes else "No scientific changes.",
        "",
    ]
    for group in (
        "Input and context",
        "Outcome",
        "Numeric value",
        "Selection and provenance",
        "Accounting and quality",
    ):
        grouped = [change for change in changes if change_group(change[0]) == group]
        if not grouped:
            continue
        lines.extend([f"## {group}", ""])
        for path, before, after in grouped:
            lines.extend(
                [
                    f"- `{case_key}.{path}`",
                    f"  - Expected: `{json.dumps(before, ensure_ascii=False, sort_keys=True)}`",
                    f"  - Actual: `{json.dumps(after, ensure_ascii=False, sort_keys=True)}`{numeric_delta(path, before, after)}",
                ]
            )
        lines.append("")
    return "\n".join(lines) + "\n"


def metadata_record(case, metadata, *, status):
    return {
        **metadata,
        **invocation_manifest(),
        "case": case.key,
        "status": status,
        "build_sha": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=BACKEND, text=True
        ).strip(),
        "platform": platform.platform(),
        "runtime_python": platform.python_version(),
        "runtime_implementation": platform.python_implementation(),
        "dirty_worktree": bool(
            subprocess.check_output(["git", "status", "--porcelain"], cwd=BACKEND, text=True)
        ),
        "dependency_lock_sha256": hashlib.sha256((BACKEND / "uv.lock").read_bytes()).hexdigest(),
    }


def compare(case, actual, inputs, metadata):
    from tests.scientific_regression.coverage import check_case

    directory = current()
    expected_path = FIXTURES / f"{case.key}.json"
    expected = json.loads(expected_path.read_text()) if expected_path.exists() else {}
    changes = differences(expected, actual)
    write_json(directory / f"{case.key}.actual.json", actual)
    report = render_diff(case.key, changes)
    validation_error = None
    try:
        check_case(case, actual)
    except AssertionError as error:
        validation_error = error
        report += f"\n## Independent validation\n\n{type(error).__name__}: {error}\n"
    write_json(
        directory / f"{case.key}.metadata.json",
        metadata_record(
            case,
            {
                **metadata,
                "comparison_complete": True,
                "validation_error": str(validation_error) if validation_error is not None else None,
            },
            status="failed" if changes or validation_error is not None else "passed",
        ),
    )
    (directory / f"{case.key}.diff.md").write_text(report)
    if (
        any("prepared_input_digest" in path for path, _, _ in changes)
        or not expected
        or validation_error is not None
    ):
        write_json(directory / f"{case.key}.inputs.json", inputs)
    candidate = candidate_directory()
    if candidate is not None:
        assert json.loads((candidate / "invocation.json").read_text()) == invocation_manifest()
        write_json(candidate / f"{case.key}.json", actual)
    if validation_error is not None:
        raise validation_error
    assert not changes, (
        f"{case.key}: scientific drift at {', '.join(path for path, _, _ in changes[:8])}; report: {directory / f'{case.key}.diff.md'}"
    )


def record_failure(case, stage, error, actual=None, inputs=None):
    directory = current()
    metadata_path = directory / f"{case.key}.metadata.json"
    if metadata_path.exists():
        metadata = json.loads(metadata_path.read_text())
        if metadata["status"] == "failed":
            return
        metadata.update(
            status="failed",
            comparison_complete=False,
            stage=stage,
            error_type=type(error).__name__,
            error=str(error),
        )
        write_json(metadata_path, metadata)
        report_path = directory / f"{case.key}.diff.md"
        report_path.write_text(
            report_path.read_text()
            + f"\n## Report completion failure\n\n{stage}: {type(error).__name__}: {error}\n"
        )
        if inputs is not None:
            write_json(directory / f"{case.key}.inputs.json", inputs)
        return
    write_json(
        metadata_path,
        metadata_record(
            case,
            {
                "stage": stage,
                "comparison_complete": False,
                "error_type": type(error).__name__,
                "error": str(error),
            },
            status="failed",
        ),
    )
    if actual is not None:
        write_json(directory / f"{case.key}.actual.json", actual)
    if inputs is not None:
        write_json(directory / f"{case.key}.inputs.json", inputs)
    (directory / f"{case.key}.diff.md").write_text(
        f"# Scientific regression: {case.key}\n\nFailed during {stage}: {type(error).__name__}: {error}\n"
    )


def collected_cases(*, candidates=False):
    directory = current()
    profile = load_profile()
    required = {case.key for case in profile.cases}
    actual_keys = {
        path.name.removesuffix(".actual.json") for path in directory.glob("*.actual.json")
    }
    assert actual_keys == required, (
        f"scientific case inventory: missing={required - actual_keys}, extra={actual_keys - required}"
    )
    actual_cases = {}
    for case in profile.cases:
        actual = json.loads((directory / f"{case.key}.actual.json").read_text())
        metadata = json.loads((directory / f"{case.key}.metadata.json").read_text())
        assert (
            metadata["profile_sha256"] == profile_digest()
            and metadata["invocation"] == invocation()
        )
        assert metadata["comparison_complete"] and metadata["validation_error"] is None, case.key
        if not candidates:
            assert metadata["status"] == "passed", case.key
        assert set(actual["responses"]) == {response.key for response in case.responses}, case.key
        assert (directory / f"{case.key}.diff.md").is_file(), case.key
        actual_cases[case.key] = actual
    from tests.scientific_regression.coverage import check_profile

    check_profile(profile, actual_cases)
    return actual_cases


def verify_pipeline_perturbation():
    proof = json.loads((current() / "pipeline-perturbation.proof.json").read_text())
    assert proof["invocation"] == invocation() and proof["profile_sha256"] == profile_digest()
    assert proof["status"] == "detected"
    assert (current() / "pipeline-perturbation.diff.md").is_file()


def verify():
    actual_cases = collected_cases()
    verify_pipeline_perturbation()
    print(f"Verified {len(actual_cases)} complete scientific cases in {current()}")


def verify_candidate():
    actual_cases = collected_cases(candidates=True)
    verify_pipeline_perturbation()
    directory = candidate_directory()
    assert directory is not None, "SCIENTIFIC_REGRESSION_CANDIDATE is required"
    assert json.loads((directory / "invocation.json").read_text()) == invocation_manifest()
    names = {path.stem for path in directory.glob("*.json") if path.name != "invocation.json"}
    assert names == set(actual_cases), "candidate case inventory differs"
    for case, actual in actual_cases.items():
        path = directory / f"{case}.json"
        changes = differences(json.loads(path.read_text()), actual)
        assert not changes, (
            f"{case}: candidate differs at {', '.join(field for field, _, _ in changes[:8])}; candidate: {path}"
        )
    print(
        f"Verified complete candidate baseline in {directory}; committed expectations remain unchanged"
    )


if __name__ == "__main__":
    {"prepare": prepare, "verify": verify, "verify-candidate": verify_candidate}[sys.argv[1]]()
