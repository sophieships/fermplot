"""Contract tests for the local CI lane graph (scripts/ci_gate.py)."""

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from uuid import UUID

import pytest
import yaml

pytestmark = [pytest.mark.tooling, pytest.mark.tooling_tree]

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "ci_gate.py"
SPEC = importlib.util.spec_from_file_location("ci_gate", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
ci_gate = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = ci_gate
SPEC.loader.exec_module(ci_gate)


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
        "ci-backend-unit",
        "test-tooling",
        "ci-integration",
        "ci-frontend-static",
        "ci-frontend-test",
        "ci-frontend-build",
        "lint-imports",
        "lint-session-commits",
        "lint-fake-db-doubles",
        "lint-http-exceptions",
        "lint-string-refusals",
        "lint-review-rules",
        "ci-scientific-versions",
    }
    assert order.index("backend-env") < order.index("ci-backend-docstyle")
    assert order.index("frontend-env") < order.index("ci-frontend-build")


def test_changed_lane_targets_resolve_in_the_gate():
    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPT_PATH.with_name("ci_changed.py")),
            "--paths-from-stdin",
            "--format",
            "targets",
        ],
        input="backend/app/db/test_database.py\nfrontend/x.tsx\ndocs/architecture.md\n",
        capture_output=True,
        check=True,
        text=True,
    )
    resolved = ci_gate.resolve(result.stdout.split())
    assert {"ci-integration", "ci-frontend-build", "ci-doc-style"} <= set(resolved)


def test_ci_changed_fails_when_the_classifier_fails(tmp_path):
    # Every python3 call is this stub, so no lane can start.
    python = tmp_path / "python3"
    python.write_text("#!/bin/sh\nexit 7\n")
    python.chmod(0o755)

    result = subprocess.run(
        ["make", "ci-changed"],
        cwd=REPO_ROOT,
        env=dict(os.environ, PATH=f"{tmp_path}:/usr/bin:/bin"),
        capture_output=True,
        check=False,
        text=True,
    )

    assert result.returncode != 0
    assert "Error 7" in result.stderr


@pytest.fixture(scope="module")
def ci_jobs():
    return yaml.safe_load((REPO_ROOT / ".github/workflows/ci.yml").read_text())["jobs"]


@pytest.fixture(scope="module")
def ci_success_steps(ci_jobs):
    return ci_jobs["ci-success"]["steps"]


def test_ci_success_needs_every_job_that_runs_before_it(ci_jobs):
    assert set(ci_jobs["ci-success"]["needs"]) == set(ci_jobs) - {"ci-success", "advance-train"}


def test_the_vitest_legs_split_the_suite_between_them(ci_jobs):
    job = ci_jobs["frontend-test"]
    legs = job["strategy"]["matrix"]["shard"]
    shards = [
        step["env"]["SHARD"].replace("${{ matrix.shard }}", str(leg))
        for leg in legs
        for step in job["steps"]
        if "SHARD" in step.get("env", {})
    ]

    assert shards == [f"{leg}/{len(legs)}" for leg in range(1, len(legs) + 1)]


DURATIONS = "integration-durations"
BACKEND_JOB = "full_backend == 'true' || needs.detect-changes.outputs.backend_unit == 'true'"


def _evaluate(expression, values):
    """Evaluate the ``&&``, ``||``, ``==`` and ``!=`` expressions that select a job."""
    source = expression.strip().removeprefix("${{").removesuffix("}}")
    for name in sorted(values, key=len, reverse=True):
        source = source.replace(name, repr(values[name]))
    return eval(" ".join(source.split()).replace("&&", "and").replace("||", "or"))  # noqa: S307


@pytest.mark.parametrize(
    ("event", "mode", "ready", "probe", "selected", "tooling", "browser"),
    [
        ("push", "full", "", "", (), "test-tooling", True),
        ("workflow_dispatch", "full", "", "", (), "test-tooling", True),
        ("workflow_dispatch", "full", "", "true", ("tooling", "browser_journey"), None, False),
        ("workflow_dispatch", "full", "", "browser", (), None, True),
        ("pull_request", "fast", "", "", (), None, False),
        ("pull_request", "fast", "", "", ("tooling_tree",), "test-tooling-tree", False),
        ("pull_request", "fast", "", "", ("tooling", "tooling_tree"), "test-tooling", False),
        ("pull_request", "fast", "", "", ("browser_journey",), None, True),
        ("pull_request", "fast", "", "", ("backend", "frontend"), None, False),
        ("pull_request", "full", "", "", ("backend",), "test-tooling", False),
        ("pull_request", "full", "true", "", (), "test-tooling", False),
        ("pull_request", "full", "true", "", ("backend",), "test-tooling", True),
        ("pull_request", "full", "true", "", ("frontend",), "test-tooling", True),
    ],
)
def test_the_event_and_the_diff_select_the_tooling_and_browser_jobs(
    ci_jobs, event, mode, ready, probe, selected, tooling, browser
):
    values = {
        "github.event_name": event,
        "steps.mode.outputs.mode": mode,
        "steps.mode.outputs.ready": ready,
        "steps.probe.outputs.probe": "true" if probe else "",
        "steps.probe.outputs.browser": "true" if probe == "browser" else "",
    } | {
        f"steps.changes.outputs.{name}": str(name in selected).lower()
        for name in ("tooling", "tooling_tree", "browser_journey", "backend", "frontend")
    }
    outputs = ci_jobs["detect-changes"]["outputs"]

    assert _evaluate(outputs["tooling"], values) is (tooling is not None)
    if tooling:
        assert _evaluate(outputs["tooling_target"], values) == tooling
    assert _evaluate(outputs["browser_journey"], values) is browser


@pytest.mark.parametrize(
    ("mode", "probe", "backend", "backend_unit", "synth", "runs"),
    [
        ("full", "", "true", "", "false", {"backend", "backend-integration", DURATIONS}),
        ("full", "", "true", "", "true", {"backend", "backend-integration", "synth", DURATIONS}),
        ("fast", "", "true", "true", "false", {"backend", DURATIONS}),
        ("fast", "", "true", "true", "true", {"backend", "synth", DURATIONS}),
        ("fast", "", "true", "false", "false", {DURATIONS}),
        ("fast", "", "false", "false", "false", {DURATIONS}),
        ("full", "true", "true", "", "true", set()),
        ("full", "", "false", "", "false", set()),
    ],
    ids=[
        "full",
        "full-synth",
        "bounded-backend",
        "bounded-synth",
        "scripts",
        "frontend",
        "probe",
        "no-backend",
    ],
)
def test_a_bounded_run_moves_the_whole_unit_suite_to_the_backend_job(
    ci_jobs, mode, probe, backend, backend_unit, synth, runs
):
    steps = {
        "steps.mode.outputs.mode": mode,
        "steps.mode.outputs.backend_unit": backend_unit,
        "steps.probe.outputs.probe": probe,
        "steps.changes.outputs.backend": backend,
        "steps.changes.outputs.synth": synth,
    }
    outputs = {
        f"needs.detect-changes.outputs.{name}": str(
            _evaluate(ci_jobs["detect-changes"]["outputs"][name], steps)
        ).lower()
        for name in ("full_backend", "backend_unit", "synth", "mode")
    }

    assert {
        job
        for job in ("backend", "backend-integration", "synth", DURATIONS)
        if _evaluate(ci_jobs[job]["if"], outputs)
    } == runs


@pytest.mark.parametrize(
    ("job", "tests"), [("backend", "unit-tests"), ("backend-integration", "integration-tests")]
)
def test_only_a_ready_pull_request_lets_the_rerun_decide_the_job(ci_jobs, job, tests):
    (first,) = [step for step in ci_jobs[job]["steps"] if step.get("id") == tests]
    (rerun,) = [
        step for step in ci_jobs[job]["steps"] if step.get("uses", "").endswith("/rerun-failures")
    ]

    def tolerated(step, ready):
        return _evaluate(step["continue-on-error"], {"needs.detect-changes.outputs.ready": ready})

    assert (tolerated(first, "true"), tolerated(rerun, "true")) == (True, False)
    assert (tolerated(first, "false"), tolerated(rerun, "false")) == (False, True)
    assert (tolerated(first, ""), tolerated(rerun, "")) == (False, True)


FAILED = (
    '<testsuite><testcase file="tests/test_a.py" classname="tests.test_a" name="test_b">'
    '<properties><property name="ci_node_id" value="tests/test_a.py::test_b"/></properties>'
    "{}</testcase></testsuite>"
)


@pytest.mark.parametrize(
    ("status", "outcome", "passes"),
    [("1", "", True), ("1", "<failure/>", False), ("2", "", False), ("", "", False)],
    ids=["intermittent", "failed-again", "collection-error", "no-status"],
)
def test_a_rerun_passes_only_after_a_complete_run_whose_failures_all_pass(
    tmp_path, status, outcome, passes
):
    action = yaml.safe_load((REPO_ROOT / ".github/actions/rerun-failures/action.yml").read_text())
    junit, rerun = tmp_path / "first.xml", tmp_path / "rerun.xml"
    junit.write_text(FAILED.format("<failure/>"))
    (tmp_path / "uv").write_text(f"#!/bin/sh\necho '{FAILED.format(outcome)}' > '{rerun}'\n")
    (tmp_path / "uv").chmod(0o755)

    result = subprocess.run(
        ["bash", "-e", "-c", action["runs"]["steps"][0]["run"]],
        cwd=REPO_ROOT / "backend",
        env={
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "RUNNER_TEMP": str(tmp_path),
            "PYTEST_MARKERS": "not integration",
            "JOB": "backend",
            "STATUS": status,
            "JUNIT": str(junit),
            "RERUN": str(rerun),
        },
        check=False,
    )

    assert (result.returncode == 0) == passes


@pytest.mark.parametrize("job", ["backend-integration", "pr-gate-integration"])
def test_the_integration_legs_split_one_weighting_between_them(ci_jobs, job):
    legs = ci_jobs[job]["strategy"]["matrix"]["shard"]
    environments = [ci_jobs[job], *ci_jobs[job]["steps"]]
    shards = [step["env"]["CI_SHARD"] for step in environments if "CI_SHARD" in step.get("env", {})]

    assert shards == [f"${{{{ matrix.shard }}}}/{len(legs)}"]
    assert "integration-durations" in ci_jobs[job]["needs"]
    (weights,) = [
        step
        for step in ci_jobs[job]["steps"]
        if step.get("with", {}).get("name") == "integration-weights"
    ]
    assert not {"if", "continue-on-error"} & set(weights)


@pytest.fixture(scope="module")
def selected_jobs_guard(ci_success_steps):
    return next(step for step in ci_success_steps if "PROOF" in step.get("env", {}))


@pytest.mark.parametrize("active", ["true", ""])
@pytest.mark.parametrize("mode", ["fast", "full", ""])
def test_ci_success_refuses_a_plan_without_an_active_head_or_a_mode(ci_success_steps, active, mode):
    step = next(step for step in ci_success_steps if "ACTIVE" in step.get("env", {}))

    guard = subprocess.run(
        ["bash", "-e", "-c", step["run"]],
        env={**os.environ, "ACTIVE": active, "MODE": mode},
        capture_output=True,
        check=False,
        text=True,
    )

    assert (guard.returncode == 0) == bool(active and mode), guard.stdout


@pytest.mark.parametrize(
    ("selection", "outcome", "passes"),
    [
        ("true", "success", True),
        ("false", "skipped", True),
        ("true", "failure", False),
        ("true", "cancelled", False),
        ("true", "skipped", False),
        ("true", "", False),
        ("", "skipped", False),
        ("false", "", False),
    ],
)
@pytest.mark.parametrize(
    "job",
    [
        "support-proof",
        "frontend",
        "frontend-test",
        "browser-journey",
        "tooling",
        "backend",
        "backend-integration",
        "backend-scale",
        "synth",
        "pr-gate",
        "pr-gate-integration",
        "metrics-ratchet",
    ],
)
def test_ci_success_requires_the_jobs_that_the_diff_selects(
    selected_jobs_guard, job, selection, outcome, passes
):
    step = selected_jobs_guard
    env = {}
    for name, lane, output in (
        ("PROOF", "support-proof", "support_proof"),
        ("FRONTEND", "frontend", "frontend"),
        ("FRONTEND_TESTS", "frontend-test", "frontend"),
        ("BROWSER", "browser-journey", "browser_journey"),
        ("TOOLING", "tooling", "tooling"),
        ("UNITS", "backend", BACKEND_JOB),
        ("DATABASE", "backend-integration", "full_backend"),
        ("SCALE", "backend-scale", "full_backend"),
        ("SYNTH", "synth", "synth"),
        ("GATE", "pr-gate", "mode == 'fast'"),
        ("GATE_DATABASE", "pr-gate-integration", "mode == 'fast'"),
        ("METRICS", "metrics-ratchet", "probe != 'true'"),
    ):
        selected = "true" if lane == "metrics-ratchet" else "false"
        if (
            job == lane
            or (job.startswith("backend-") and output == "full_backend")
            or (job.startswith("frontend") and output == "frontend")
            or (job.startswith("pr-gate") and output == "mode == 'fast'")
        ):
            selected = selection
        result = outcome if job == lane else "success" if selected == "true" else "skipped"
        env[name] = (
            step["env"][name]
            .replace("${{ needs.detect-changes.outputs." + output + " }}", selected)
            .replace("${{ needs." + lane + ".result }}", result)
        )

    guard = subprocess.run(
        ["bash", "-e", "-c", step["run"]],
        env={**os.environ, **env},
        capture_output=True,
        check=False,
        text=True,
    )

    assert (guard.returncode == 0) == passes, guard.stdout


@pytest.mark.parametrize(
    ("installed", "runs"), [("4.37.1", True), ("4.37.10", False), (None, False)]
)
def test_the_support_proof_compiles_again_with_the_pinned_lean_only(tmp_path, installed, runs):
    (tmp_path / "lean-toolchain").write_text("leanprover/lean4:v4.37.1\n")
    (tmp_path / "Makefile").write_text("check: module\nmodule:\n\t@echo compiled > module\n")
    (tmp_path / "module").write_text("earlier build\n")
    if installed:
        lean = tmp_path / "lean"
        lean.write_text(f"#!/bin/sh\necho 'Lean (version {installed}, x86_64, Release)'\n")
        lean.chmod(0o755)

    result = subprocess.run(
        ["make", "ci-support-proof", "CI_ENV_READY=1", f"SUPPORT_PROOF={tmp_path}"],
        cwd=REPO_ROOT,
        env=dict(os.environ, PATH=f"{tmp_path}:/usr/bin:/bin"),
        capture_output=True,
        check=False,
        text=True,
    )

    assert (result.returncode == 0) == runs, result.stderr
    assert (tmp_path / "module").read_text() == ("compiled\n" if runs else "earlier build\n")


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
        "ci-frontend-static",
        "ci-frontend-build",
        "ci-frontend-test",
    ]
    all_names = [*names, "backend-env", "frontend-env"]
    (tmp_path / "Makefile").write_text(
        " ".join(all_names) + ":\n"
        '\t@echo "$@" >> executed\n'
        '\t@test "$$CI_ENV_READY" = 1\n'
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
    blocked = set(names[:2]) if failed == "backend-env" else set()
    assert set(executed) == set(all_names) - blocked
    if failed != "backend-env":
        assert executed.index("test-integration") < executed.index("ci-integration")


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
    output.write(json.dumps({'args': sys.argv[1:], 'database': os.getenv('TEST_DATABASE_URL'), 'core_only': os.getenv('CORE_ONLY_TEST_PATHS')}) + '\\n')
"""
    )
    probe.chmod(0o755)
    suite = "not integration and not performance and not synth"
    markers = {
        "ci-performance": "performance",
        "ci-backend-unit": f"not tooling and {suite}",
        "test-tooling": f"tooling and {suite}",
        "test-tooling-tree": f"tooling_tree and {suite}",
    }
    for target in ("test-unit", "coverage", "ci-scientific", *markers):
        output = tmp_path / target
        result = subprocess.run(
            ["make", "--no-print-directory", target, "CI_ENV_READY=1", "TEST_PATHS=tests/probe.py"],
            cwd=REPO_ROOT,
            env=dict(
                os.environ,
                PATH=f"{tmp_path}:{os.environ['PATH']}",
                CAPTURE=str(output),
                CORE_ONLY_TEST_PATHS="tests/probe.py",
            ),
            capture_output=True,
            check=False,
            text=True,
            timeout=10,
        )
        assert result.returncode == 0, result.stderr
        commands = [json.loads(line) for line in output.read_text().splitlines()]
        unit = next(c for c in commands if "pytest" in c["args"][:4])
        args = [
            expanded
            for arg in unit["args"][unit["args"].index("pytest") + 1 :]
            for expanded in (
                (REPO_ROOT / "backend" / arg[1:]).read_text().splitlines()
                if arg.startswith("@")
                else [arg]
            )
        ]
        assert unit["database"] is None
        assert args[args.index("-m") + 1] == markers.get(
            target, "not integration and not performance"
        )
        # The gate exports the narrowing for its selected files; a whole suite must not see it.
        assert (unit["core_only"] is None) == (target in markers and target != "ci-performance")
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
