"""Contract tests for the local CI lane graph (scripts/ci_gate.py)."""

import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path
from uuid import UUID

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "ci_gate.py"
SPEC = importlib.util.spec_from_file_location("ci_gate", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
ci_gate = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = ci_gate
SPEC.loader.exec_module(ci_gate)

CI_CHANGED_PATH = REPO_ROOT / "scripts" / "ci_changed.py"
CHANGED_SPEC = importlib.util.spec_from_file_location("ci_changed_for_gate", CI_CHANGED_PATH)
assert CHANGED_SPEC is not None and CHANGED_SPEC.loader is not None
ci_changed = importlib.util.module_from_spec(CHANGED_SPEC)
sys.modules[CHANGED_SPEC.name] = ci_changed
CHANGED_SPEC.loader.exec_module(ci_changed)

MAKEFILE = (REPO_ROOT / "Makefile").read_text()
MAKE_TARGETS = set(re.findall(r"^([A-Za-z][\w-]*):", MAKEFILE, flags=re.MULTILINE))


def test_every_lane_is_a_make_target():
    missing = sorted(name for name in ci_gate.LANES if name not in MAKE_TARGETS)
    assert missing == []


def test_dependencies_name_known_lanes_and_form_a_dag():
    for lane in ci_gate.LANES.values():
        for dep in lane.deps:
            assert dep in ci_gate.LANES, (lane.name, dep)
    order = ci_gate.resolve(["ci"])
    seen: set[str] = set()
    for name in order:
        assert set(ci_gate.LANES[name].deps) <= seen, name
        seen.add(name)


def test_full_gate_covers_every_serial_lane():
    serial = re.search(r"^ci-serial:(.*)$", MAKEFILE, flags=re.MULTILINE)
    assert serial is not None
    serial_lanes = set(serial.group(1).split())
    expanded: set[str] = set()
    for name in serial_lanes:
        expanded.update(ci_gate.ALIASES.get(name, (name,)))
    gate_lanes = {name for name in ci_gate.resolve(["ci"]) if not ci_gate.LANES[name].env}
    assert expanded == gate_lanes


def test_containment_is_required_after_native_integration_and_excluded_from_fast():
    full = ci_gate.resolve(["ci"])
    assert full.index("ci-integration") < full.index("ci-response-containment")
    assert "ci-integration" in ci_gate.LANES["ci-response-containment"].deps
    assert "ci-response-containment" not in ci_gate.resolve(["ci-fast"])


def test_production_build_depends_on_the_authoritative_static_lane():
    build = ci_gate.LANES["ci-frontend-build"]
    assert "ci-frontend-static" in build.deps
    # Only the gate may switch the duplicate pass off, and only for the build lane.
    assert "CI_STATIC_CHECKED" not in MAKEFILE.split("ci-frontend-build:")[1].split("\n\n")[0]
    source = SCRIPT_PATH.read_text()
    assert 'if run.lane.name == "ci-frontend-build":' in source
    assert 'env["CI_STATIC_CHECKED"] = "1"' in source


def test_changed_lane_targets_resolve_in_the_gate():
    lanes, _ = ci_changed.classify_paths(["backend/app/db/test_database.py", "frontend/x.tsx"])
    targets = lanes.make_targets().split()
    resolved = ci_gate.resolve(targets)
    assert "ci-integration" in resolved and "ci-frontend-build" in resolved


def test_lanes_do_not_resync_under_the_gate():
    recipes = MAKEFILE.split("backend-env:")[1]
    lane_syncs = [
        line for line in recipes.splitlines() if "uv sync" in line or "bun install" in line
    ]
    # Only the env targets themselves install anything.
    assert lane_syncs == [
        "\tcd backend && uv sync --locked --no-dev $(BACKEND_GROUPS)",
        "\tcd frontend && bun install --frozen-lockfile",
    ]


def test_cancel_can_reenter_the_scheduler_lock_without_deadlocking():
    code = """
import signal
from scripts.ci_gate import Gate

gate = Gate([], cpu_budget=1, label="test", quiet=True)
with gate.lock:
    gate.cancel(signal.SIGINT)
assert gate.cancelled == signal.SIGINT
"""

    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=2,
    )

    assert result.returncode == 0, result.stderr


def test_scientific_fallback_is_independent_and_not_duplicated_in_full_gate():
    assert ci_gate.resolve(["ci-scientific"]) == ["backend-env", "ci-scientific"]
    assert "ci-scientific" not in ci_gate.resolve(["ci"])
    assert "ci-scientific" not in ci_gate.resolve(["ci-fast"])
    assert "ci-scientific" not in ci_gate.resolve(["ci-scientific", "ci-integration"])


def test_scientific_make_targets_enforce_inventory_and_strip_unit_dsns():
    integration = MAKEFILE.split("ci-integration: test-db-check\n")[1].split("\n\n")[0]
    focused = MAKEFILE.split("ci-scientific: ci-scientific-case\n")[1].split("\n\n")[0]
    single = MAKEFILE.split("ci-scientific-case: ci-scientific-unit test-db-check\n")[1].split("\n\n")[0]
    unit = MAKEFILE.split("ci-scientific-unit:\n")[1].split("\n\n")[0]

    assert "scientific_regression.report prepare" in integration
    assert "scientific_regression.report verify" in integration
    assert "scientific_regression.report prepare" in single
    assert "scientific_regression.report verify" in focused
    assert "env -u TEST_DATABASE_URL -u TEST_MIGRATION_DATABASE_URL" in unit
    assert "tests/test_scientific_methods.py" in unit
    assert "tests/test_unit_conversion.py" in unit
    candidate = MAKEFILE.split("ci-scientific-candidate-verify:\n")[1].split("\n\n")[0]
    assert "scientific_regression.report verify-candidate" in candidate
    assert "env -u TEST_DATABASE_URL -u TEST_MIGRATION_DATABASE_URL" in candidate
    assert "app.db.test_database" not in candidate


def test_hosted_scientific_fallback_is_required_and_preserves_failure_artifacts():
    workflow = (REPO_ROOT / ".github/workflows/ci.yml").read_text()
    focused = workflow.split("  scientific:\n")[1].split("  frontend:\n")[0]
    gate = workflow.split("  ci-success:\n")[1]
    push = workflow.split("  push:\n")[1].split("  workflow_dispatch:")[0]

    assert "needs.detect-changes.outputs.backend == 'false'" in focused
    assert "run: make ci-scientific CI_ENV_READY=1" in focused
    assert "      - scientific\n" in gate
    assert "Require exactly one successful scientific execution" in gate
    assert workflow.count("name: Upload scientific comparison artifacts\n        if: always()") == 2
    assert workflow.count("if-no-files-found: error") == 2
    assert workflow.count("path: .scientific-regression/\n          include-hidden-files: true") == 2
    assert "scientific_regression.report verify" in workflow
    assert "paths:" not in push
    assert "SCIENTIFIC_REGRESSION_INVOCATION: ${{ github.run_id }}-${{ github.run_attempt }}-backend" in workflow
    assert "SCIENTIFIC_REGRESSION_INVOCATION: ${{ github.run_id }}-${{ github.run_attempt }}-scientific" in focused


@pytest.mark.parametrize("supplied", [None, "hosted-42-3-scientific"])
def test_scientific_invocation_is_stable_and_inherited_by_child_make(tmp_path, supplied):
    probe = tmp_path / "probe.mk"
    probe.write_text(
        f"include {REPO_ROOT / 'Makefile'}\n"
        "probe:\n"
        '\t@echo "$(SCIENTIFIC_REGRESSION_INVOCATION)"\n'
        '\t@echo "$(SCIENTIFIC_REGRESSION_INVOCATION)"\n'
        f'\t@$(MAKE) --no-print-directory -f "{probe}" child\n'
        "child:\n"
        '\t@echo "$(SCIENTIFIC_REGRESSION_INVOCATION)"\n'
        '\t@echo "$$SCIENTIFIC_REGRESSION_INVOCATION"\n'
    )
    env = dict(os.environ)
    env.pop("SCIENTIFIC_REGRESSION_INVOCATION", None)
    if supplied is not None:
        env["SCIENTIFIC_REGRESSION_INVOCATION"] = supplied
    result = subprocess.run(
        ["make", "--no-print-directory", "-f", str(probe), "probe"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )

    tokens = result.stdout.splitlines()
    assert len(tokens) == 4
    assert len(set(tokens)) == 1
    if supplied is None:
        assert UUID(tokens[0]).hex == tokens[0]
    else:
        assert tokens[0] == supplied


def test_failed_integration_skips_transitive_dependents_and_finishes_independent_lanes(tmp_path):
    (tmp_path / "Makefile").write_text(
        "backend-env ci-compose ci-response-containment ci-export-containment:\n"
        '\t@echo "$@" >> executed\n'
        "ci-integration:\n"
        '\t@echo "$@" >> executed\n'
        "\t@exit 1\n"
    )
    code = """
import sys
from pathlib import Path
from scripts import ci_gate

ci_gate.REPO_ROOT = Path(sys.argv[1])
names = ci_gate.resolve(["ci-export-containment", "ci-compose"])
gate = ci_gate.Gate(list(reversed(names)), cpu_budget=1, label="test", quiet=True)
raise SystemExit(gate.run_all())
"""
    result = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path)],
        cwd=REPO_ROOT,
        env=dict(os.environ, CI_TIMING_FILE=str(tmp_path / "timings.ndjson")),
        capture_output=True,
        text=True,
        timeout=10,
    )

    assert result.returncode == 1, result.stderr
    assert (tmp_path / "executed").read_text().splitlines() == [
        "backend-env", "ci-integration", "ci-compose",
    ]
    for lane in ("ci-response-containment", "ci-export-containment"):
        assert re.search(rf"{lane}\s+not run", result.stderr), result.stderr
