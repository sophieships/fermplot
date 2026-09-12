"""Write reviewable drift evidence and verify the complete current invocation."""

import json
import hashlib
import os
import platform
import subprocess
import sys
from pathlib import Path
import re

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


def prepare():
    root = output_root()
    if root == FIXTURES or FIXTURES in root.parents:
        raise ValueError("report output cannot overwrite tracked expectations")
    root.mkdir(parents=True, exist_ok=True)
    token = invocation()
    directory = root / token
    directory.mkdir()
    manifest = {"invocation": token, "profile_sha256": profile_digest()}
    (directory / "invocation.json").write_text(json.dumps(manifest))
    (root / "current.json").write_text(json.dumps(manifest))
    return directory


def current():
    directory = output_root() / invocation()
    manifest = json.loads((directory / "invocation.json").read_text())
    assert manifest == {"invocation": directory.name, "profile_sha256": profile_digest()}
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


def display(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def numeric_delta(path, before, after):
    if path.endswith("hexadecimal") and isinstance(before, str) and isinstance(after, str):
        left, right = float.fromhex(before), float.fromhex(after)
        relative = "undefined (zero baseline)" if left == 0 else str(abs(right - left) / abs(left))
        return f"; decimal {left!r} → {right!r}; absolute delta {abs(right - left)!r}; relative delta {relative}"
    return ""


def compare(case, actual, inputs, metadata):
    directory = current()
    expected_path = FIXTURES / f"{case.key}.json"
    expected = json.loads(expected_path.read_text()) if expected_path.exists() else {}
    changes = differences(expected, actual)
    metadata = {
        **metadata,
        "invocation": directory.name,
        "profile_sha256": profile_digest(),
        "case": case.key,
        "status": "failed" if changes else "passed",
        "build_sha": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=BACKEND, text=True
        ).strip(),
        "platform": platform.platform(),
        "dirty_worktree": bool(
            subprocess.check_output(["git", "status", "--porcelain"], cwd=BACKEND, text=True)
        ),
        "dependency_lock_sha256": hashlib.sha256((BACKEND / "uv.lock").read_bytes()).hexdigest(),
    }
    for suffix, value in (("actual", actual), ("metadata", metadata)):
        (directory / f"{case.key}.{suffix}.json").write_text(json.dumps(value, indent=2) + "\n")
    lines = [
        f"# Scientific regression: {case.key}",
        "",
        "No scientific changes." if not changes else f"{len(changes)} changed fields.",
        "",
    ]
    for path, before, after in changes:
        lines.extend(
            [
                f"- `{case.key}.{path}`",
                f"  - Expected: `{display(before)}`",
                f"  - Actual: `{display(after)}`{numeric_delta(path, before, after)}",
            ]
        )
    (directory / f"{case.key}.diff.md").write_text("\n".join(lines) + "\n")
    if any("prepared_input_digest" in path for path, _, _ in changes) or not expected:
        (directory / f"{case.key}.inputs.json").write_text(json.dumps(inputs, indent=2) + "\n")
    candidate = os.environ.get("SCIENTIFIC_REGRESSION_CANDIDATE")
    if candidate:
        target = Path(candidate).resolve()
        if target == FIXTURES or FIXTURES in target.parents:
            raise ValueError("candidate output cannot overwrite tracked expectations")
        target.mkdir(parents=True, exist_ok=True)
        (target / f"{case.key}.json").write_text(json.dumps(actual, indent=2) + "\n")
    assert not changes, (
        f"{case.key}: scientific drift at {', '.join(path for path, _, _ in changes[:8])}; report: {directory / f'{case.key}.diff.md'}"
    )


def verify():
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
        actual_cases[case.key] = actual
        assert metadata["profile_sha256"] == profile_digest()
        assert metadata["invocation"] == directory.name and metadata["status"] == "passed", case.key
        assert set(actual["responses"]) == {response.key for response in case.responses}, case.key
        assert (directory / f"{case.key}.diff.md").is_file(), case.key
    from tests.scientific_regression.coverage import check_profile

    check_profile(profile, actual_cases)
    print(f"Verified {len(required)} complete scientific cases in {directory}")


if __name__ == "__main__":
    {"prepare": prepare, "verify": verify}[sys.argv[1]]()
