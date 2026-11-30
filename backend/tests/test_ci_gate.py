"""Contract tests for the local CI lane graph (scripts/ci_gate.py)."""

import importlib.util
import json
import os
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


def test_the_full_gate_runs_every_lane_main_validates_after_its_environment():
    order = ci_gate.resolve(["ci"])

    assert set(order) == {
        "backend-env",
        "frontend-env",
        "ci-compose",
        "ci-conflict-markers",
        "ci-doc-style",
        "ci-security",
        "ci-backend-docstyle",
        "ci-backend-docs-validate",
        "ci-backend-unit",
        "ci-integration",
        "ci-docs",
        "ci-frontend-static",
        "ci-frontend-test",
        "ci-frontend-build",
        "lint-imports",
        "lint-session-commits",
        "lint-string-refusals",
        "ci-scientific-versions",
    }
    assert order.index("backend-env") < order.index("ci-backend-docstyle")
    assert (
        order.index("frontend-env")
        < order.index("ci-frontend-static")
        < order.index("ci-frontend-build")
    )


def test_changed_lane_targets_resolve_in_the_gate():
    lanes, _ = ci_changed.classify_paths(["backend/app/db/test_database.py", "frontend/x.tsx"])
    targets = lanes.make_targets().split()
    resolved = ci_gate.resolve(targets)
    assert "ci-integration" in resolved and "ci-frontend-build" in resolved


def test_cancel_can_reenter_the_scheduler_lock_without_deadlocking():
    code = """
import signal
from scripts.ci_gate import Gate

gate = Gate([], cpu_budget=1, quiet=True)
with gate.lock:
    gate.cancel(signal.SIGINT)
assert gate.cancelled == signal.SIGINT
"""

    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=REPO_ROOT,
        capture_output=True,
        check=False,
        text=True,
        timeout=2,
    )

    assert result.returncode == 0, result.stderr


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


@pytest.mark.parametrize(
    "failed", ["test-integration", "ci-integration", "backend-env", "ci-frontend-static"]
)
def test_independent_lanes_complete_after_failure_and_required_preparation_blocks(tmp_path, failed):
    names = [
        "test-integration",
        "ci-integration",
        "ci-compose",
        "ci-frontend-build",
        "ci-frontend-test",
    ]
    all_names = [*names, "backend-env", "frontend-env", "ci-frontend-static"]
    (tmp_path / "Makefile").write_text(
        " ".join(all_names) + ":\n"
        '\t@echo "$@" >> executed\n'
        '\t@test "$$CI_ENV_READY" = 1\n'
        '\t@if [ "$@" = ci-frontend-build ]; then test "$$CI_STATIC_CHECKED" = 1; fi\n'
        f'\t@test "$@" != "{failed}"\n'
    )
    code = """
import sys
from pathlib import Path
from scripts import ci_gate
ci_gate.REPO_ROOT = Path(sys.argv[1])
gate = ci_gate.Gate(ci_gate.resolve(sys.argv[2:]), cpu_budget=8, quiet=True)
raise SystemExit(gate.run_all())
"""
    result = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path), *reversed(names)],
        cwd=REPO_ROOT,
        capture_output=True,
        check=False,
        text=True,
        timeout=10,
    )
    assert result.returncode == 1, result.stderr
    executed = (tmp_path / "executed").read_text().splitlines()
    blocked = (
        set(names[:2])
        if failed == "backend-env"
        else ({"ci-frontend-build"} if failed == "ci-frontend-static" else set())
    )
    assert set(executed) == set(all_names) - blocked
    if failed != "backend-env":
        assert executed.index("test-integration") < executed.index("ci-integration")
    if "ci-frontend-build" in executed:
        assert executed.index("ci-frontend-static") < executed.index("ci-frontend-build")


def test_the_pull_request_gate_runs_its_test_lanes_together_on_six_cpus(tmp_path):
    together = ["test-unit", "test-integration", "ci-frontend-static"]
    (tmp_path / "Makefile").write_text(
        " ".join(together) + ":\n"
        "\t@touch started-$@\n"
        "\t@for i in $$(seq 400); do [ $$(ls started-* | wc -l) -ge 3 ] && exit 0; sleep 0.05; done; exit 1\n"
        "backend-env frontend-env ci-compose test-frontend:\n"
        "\t@true\n"
    )
    code = """
import sys
from pathlib import Path
from scripts import ci_gate
ci_gate.REPO_ROOT = Path(sys.argv[1])
gate = ci_gate.Gate(ci_gate.resolve(sys.argv[2:]), cpu_budget=6, quiet=True)
raise SystemExit(gate.run_all())
"""
    result = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path), "ci-compose", *together, "test-frontend"],
        cwd=REPO_ROOT,
        capture_output=True,
        check=False,
        text=True,
        timeout=60,
    )

    assert result.returncode == 0, result.stderr


def test_make_routes_preserve_scientific_evidence_and_isolate_performance(tmp_path):
    probe = tmp_path / "uv"
    probe.write_text(
        f"#!{sys.executable}\n"
        + """
import json, os, sys
with open(os.environ['CAPTURE'], 'a') as output:
    output.write(json.dumps({'args': sys.argv[1:], 'database': os.getenv('TEST_DATABASE_URL')}) + '\\n')
"""
    )
    probe.chmod(0o755)
    for target in ("test-unit", "ci-backend-unit", "ci-performance", "coverage", "ci-scientific"):
        output = tmp_path / target
        result = subprocess.run(
            ["make", "--no-print-directory", target, "CI_ENV_READY=1", "TEST_PATHS=tests/probe.py"],
            cwd=REPO_ROOT,
            env=dict(os.environ, PATH=f"{tmp_path}:{os.environ['PATH']}", CAPTURE=str(output)),
            capture_output=True,
            check=False,
            text=True,
            timeout=10,
        )
        assert result.returncode == 0, result.stderr
        commands = [json.loads(line) for line in output.read_text().splitlines()]
        unit = next(c for c in commands if c["args"][:2] == ["run", "pytest"])
        args = [
            expanded
            for arg in unit["args"]
            for expanded in (
                (REPO_ROOT / "backend" / arg[1:]).read_text().splitlines()
                if arg.startswith("@")
                else [arg]
            )
        ]
        assert unit["database"] is None
        assert args[args.index("-m") + 1] == (
            "performance"
            if target == "ci-performance"
            else "not integration and not performance and not synth"
            if target == "ci-backend-unit"
            else "not integration and not performance"
        )
        if target in {"coverage", "ci-scientific"}:
            steps = [c["args"] for c in commands]
            prepare = steps.index(
                ["run", "python", "-m", "tests.scientific_regression.report", "prepare"]
            )
            verify = steps.index(
                ["run", "python", "-m", "tests.scientific_regression.report", "verify"]
            )
            integration = next(i for i, args in enumerate(steps) if "--reset" in args)
            assert prepare < integration < verify


class _Spawned:
    def __init__(self, argv):
        self.argv = argv
        self.terminated = False

    def terminate(self):
        self.terminated = True


class _PassingGate:
    def __init__(self, *_args, **_kwargs):
        pass

    def say(self, _message):
        pass

    def run_all(self):
        return 0


@pytest.fixture
def spawned(monkeypatch):
    calls: list[_Spawned] = []

    def popen(argv, *_args, **_kwargs):
        calls.append(_Spawned(argv))
        return calls[-1]

    monkeypatch.setattr(ci_gate.subprocess, "Popen", popen)
    monkeypatch.setattr(ci_gate, "Gate", _PassingGate)
    return calls


def test_the_gate_keeps_macos_awake_until_it_finishes(monkeypatch, spawned):
    monkeypatch.setattr(ci_gate.sys, "platform", "darwin")
    monkeypatch.setattr(ci_gate.shutil, "which", lambda name: f"/usr/bin/{name}")

    assert ci_gate.main(["ci-fast"]) == 0

    assert [call.argv for call in spawned] == [
        ["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())]
    ]
    assert spawned[0].terminated


@pytest.mark.parametrize(
    ("platform", "caffeinate"), [("linux", "/usr/bin/caffeinate"), ("darwin", None)]
)
def test_the_gate_spawns_nothing_without_macos_caffeinate(
    monkeypatch, spawned, platform, caffeinate
):
    monkeypatch.setattr(ci_gate.sys, "platform", platform)
    monkeypatch.setattr(ci_gate.shutil, "which", lambda _name: caffeinate)

    assert ci_gate.main(["ci-fast"]) == 0

    assert spawned == []
