"""Contract tests for the local CI lane graph (scripts/ci_gate.py)."""

import importlib.util
import re
import subprocess
import sys
from pathlib import Path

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
    """`make ci` must prove everything `make ci-serial` proves."""
    serial = re.search(r"^ci-serial:(.*)$", MAKEFILE, flags=re.MULTILINE)
    assert serial is not None
    serial_lanes = set(serial.group(1).split())
    expanded: set[str] = set()
    for name in serial_lanes:
        expanded.update(ci_gate.ALIASES.get(name, (name,)))
    gate_lanes = {name for name in ci_gate.resolve(["ci"]) if not ci_gate.LANES[name].env}
    assert expanded == gate_lanes


def test_production_build_depends_on_the_authoritative_static_lane():
    """The gate disables Next's repeat lint/type pass, so static must gate build."""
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
    """With CI_ENV_READY=1 no lane may run its own dependency sync."""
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
    """A signal may interrupt the main thread while run_all already holds its lock."""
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
