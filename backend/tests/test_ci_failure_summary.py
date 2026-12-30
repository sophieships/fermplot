import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.tooling

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "ci_failure_summary.py"


def _run(*args, env=None):
    subprocess.run([sys.executable, str(SCRIPT), *args], env=env, check=True)


def _report(tmp_path, job, cases, rerun=None):
    initial = tmp_path / "initial.xml"
    initial.write_text(f"<testsuites><testsuite>{cases}</testsuite></testsuites>")
    output = tmp_path / f"{job}.json"
    options = []
    if rerun is not None:
        retry = tmp_path / "rerun.xml"
        retry.write_text(f"<testsuite>{rerun}</testsuite>")
        options = ["--rerun", retry]
    _run("report", job, initial, output, *options)
    return json.loads(output.read_text())


def test_reports_failed_and_errored_cases_with_the_first_twenty_lines(tmp_path):
    traceback = "\n".join(f"line {number}" for number in range(1, 23))
    failures = _report(
        tmp_path,
        "backend",
        f"""
        <testcase file="tests/test_import.py" classname="tests.test_import.TestImport"
                  name="test_bad_row[header::name]">
          <properties><property name="ci_node_id"
            value="tests/test_import.py::TestImport::test_bad_row[header::name]"/></properties>
          <failure message="AssertionError: wrong header">{traceback}</failure>
        </testcase>
        <testcase file="tests/test_import.py" classname="tests.test_import" name="test_setup">
          <error message="RuntimeError: fixture broke"/>
        </testcase>
        <testcase file="tests/test_import.py" classname="tests.test_import" name="test_passed"/>
        """,
    )

    assert [(case["node_id"], case["status"]) for case in failures] == [
        ("tests/test_import.py::TestImport::test_bad_row[header::name]", "not rerun"),
        ("tests/test_import.py::test_setup", "not rerun"),
    ]
    lines = failures[0]["failure"].splitlines()
    assert (len(lines), lines[0], lines[-1]) == (20, "line 1", "line 20")
    assert failures[1]["failure"] == "RuntimeError: fixture broke"


def test_classifies_pass_failure_skip_and_absence_in_rerun(tmp_path):
    def case(name, result):
        return (
            f'<testcase file="tests/test_jobs.py" classname="tests.test_jobs" name="{name}">'
            f"{result}</testcase>"
        )

    failures = _report(
        tmp_path,
        "backend-integration-3",
        "".join(case(name, "<failure/>") for name in ("test_a", "test_b", "test_c", "test_d")),
        case("test_a", "")
        + case("test_b", "")
        + case("test_b", "<error/>")
        + case("test_c", "<skipped/>"),
    )

    assert {entry["node_id"]: entry["status"] for entry in failures} == {
        "tests/test_jobs.py::test_a": "flaky",
        "tests/test_jobs.py::test_b": "failed",
        "tests/test_jobs.py::test_c": "not rerun",
        "tests/test_jobs.py::test_d": "not rerun",
    }


@pytest.mark.parametrize(
    ("job", "attributes", "command"),
    [
        (
            "backend",
            'file="tests/test_parse.py" classname="tests.test_parse" name="test_row"',
            (
                "cd backend && env -u TEST_DATABASE_URL -u TEST_MIGRATION_DATABASE_URL "
                "UV_NO_SYNC=1 RATE_LIMIT_DATA=2/minute uv run pytest -n 0 "
                "-m 'not tooling and not integration and not performance and not synth' "
                "tests/test_parse.py::test_row"
            ),
        ),
        (
            "tooling",
            'file="tests/test_ops_deploy.py" classname="tests.test_ops_deploy" name="test_lock"',
            (
                "cd backend && env -u TEST_DATABASE_URL -u TEST_MIGRATION_DATABASE_URL "
                "UV_NO_SYNC=1 RATE_LIMIT_DATA=2/minute uv run pytest -n 0 "
                "-m 'tooling and not integration and not performance and not synth' "
                "tests/test_ops_deploy.py::test_lock"
            ),
        ),
        (
            "backend-integration-8",
            'file="tests/test_runs.py" classname="tests.test_runs.TestAPI" name="test_list"',
            (
                "make test-integration TEST_PATHS=tests/test_runs.py::TestAPI::test_list "
                "CI_INTEGRATION_WORKERS=0"
            ),
        ),
        (
            "frontend-2",
            'classname="src/routes/(user)/runs.test.ts" name="Runs &gt; loads rows"',
            "cd frontend && bun run test:run 'src/routes/(user)/runs.test.ts'",
        ),
    ],
)
def test_reproduction_command_for_each_job(tmp_path, job, attributes, command):
    failures = _report(tmp_path, job, f"<testcase {attributes}><failure/></testcase>")

    assert [entry["repro"] for entry in failures] == [command]


@pytest.mark.parametrize(
    ("initial", "rerun", "passes"),
    [
        ("<failure/>", "", True),
        ("<failure/>", "<failure/>", False),
        ("<failure/>", "<skipped/>", False),
        ("<failure/>", None, False),
        ("", "", False),
    ],
    ids=["intermittent", "failed-again", "skipped", "missing-from-rerun", "no-failure"],
)
def test_only_failures_that_all_pass_their_rerun_count_as_intermittent(
    tmp_path, initial, rerun, passes
):
    case = '<testcase file="tests/test_runs.py" classname="tests.test_runs" name="test_query">'
    first, second = tmp_path / "first.xml", tmp_path / "second.xml"
    first.write_text(f"<testsuite>{case}{initial}</testcase></testsuite>")
    body = "" if rerun is None else f"{case}{rerun}</testcase>"
    second.write_text(f"<testsuite>{body}</testsuite>")

    result = subprocess.run(
        [sys.executable, str(SCRIPT), "report", "backend", str(first), os.devnull]
        + ["--rerun", str(second), "--require-flaky"],
        check=False,
    )

    assert (result.returncode == 0) == passes


DIE = "os._exit(9)"
ON_GW0 = 'if os.environ.get("PYTEST_XDIST_WORKER") == "gw0": os._exit(9)'


@pytest.mark.parametrize(
    ("at_import", "in_a_test", "at_the_end", "status"),
    [
        ("", "", "", "flaky"),
        (ON_GW0, "", "", "worker lost"),
        ("", DIE, "", "worker lost"),
        ("", "", ON_GW0, "worker lost"),
    ],
    ids=["no-death", "import", "test", "session-finish"],
)
def test_a_lost_worker_never_counts_as_intermittent(
    tmp_path, at_import, in_a_test, at_the_end, status
):
    (tmp_path / "conftest.py").write_text(
        f"import os\ndef pytest_sessionfinish():\n    {at_the_end or 'pass'}\n"
    )
    # Both failures happen only under xdist, so the serial rerun passes.
    (tmp_path / "test_once.py").write_text(
        f"import os\n{at_import}\n"
        "PARALLEL = 'PYTEST_XDIST_WORKER' in os.environ\n"
        "def test_intermittent(): assert not PARALLEL\n"
        f"def test_other():\n    if PARALLEL: {in_a_test or 'pass'}\n"
    )

    def run(junit, *args):
        return subprocess.run(
            [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-p", "tests.ci_rerun"]
            + ["--rootdir", str(tmp_path), "-o", "junit_family=xunit1"]
            + [f"--junitxml={junit}", *args, str(tmp_path)],
            cwd=SCRIPT.parents[1] / "backend",
            env={k: v for k, v in os.environ.items() if not k.startswith("PYTEST_XDIST")},
            check=False,
        ).returncode

    first, second = tmp_path / "first.xml", tmp_path / "second.xml"
    report = tmp_path / "report.json"
    assert run(first, "-n2", "--dist=worksteal") == 1
    _run("report", "backend", str(first), str(report))
    assert run(second, "-n0", f"--ci-rerun-from={report}") == 0

    verdict = subprocess.run(
        [sys.executable, str(SCRIPT), "report", "backend", str(first), str(report)]
        + ["--rerun", str(second), "--require-flaky"],
        check=False,
    )

    assert {failure["status"] for failure in json.loads(report.read_text())} == {status}
    assert (verdict.returncode == 0) == (status == "flaky")


def test_merges_job_reports_and_writes_one_markdown_table(tmp_path):
    _report(
        tmp_path,
        "backend-integration-8",
        '<testcase file="tests/test_runs.py" classname="tests.test_runs" name="test_query">'
        '<error message="expected x | got &lt;y&gt;"/></testcase>',
    )
    _report(
        tmp_path,
        "frontend",
        '<testcase classname="src/runs.test.ts" name="loads rows"><failure/></testcase>',
    )
    output = tmp_path / "combined.json"
    summary = tmp_path / "summary.md"
    _run(
        "merge",
        output,
        tmp_path / "frontend.json",
        tmp_path / "backend-integration-8.json",
        env={**os.environ, "GITHUB_STEP_SUMMARY": str(summary)},
    )

    assert [entry["node_id"] for entry in json.loads(output.read_text())] == [
        "tests/test_runs.py::test_query",
        "src/runs.test.ts::loads rows",
    ]
    table = [line for line in summary.read_text().splitlines() if line.startswith("|")]
    assert len(table) == 4
    assert "<code>backend-integration-8</code>" in table[2]
    assert "expected x &#124; got &lt;y&gt;" in table[2]
    assert "<code>cd frontend &amp;&amp; bun run test:run src/runs.test.ts</code>" in table[3]
