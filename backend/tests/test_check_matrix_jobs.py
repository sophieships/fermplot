"""CI success requires every expected leg of a matrix job that ran."""

import json
import re
import subprocess
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.tooling

GITHUB = Path(__file__).resolve().parents[2] / ".github"
CHECK = GITHUB / "actions/check-matrix-jobs/check.cjs"
SELECTED = "Frontend unit tests ({})"

# Each listing is one poll's answer; the last one repeats. The clock moves only in sleep.
HARNESS = """
const { MATRIX_JOBS, check } = require(process.argv[1]);
const { result, listings } = JSON.parse(process.argv[2]);
const needs = Object.fromEntries(Object.keys(MATRIX_JOBS).map((id) => [id, { result: 'skipped' }]));
needs['frontend-test'].result = result;
let clock = 0;
let polls = 0;
const errors = [];
const attempts = new Set();
check({
  github: {
    rest: { actions: {} },
    paginate: async (_route, { attempt_number }) => {
      attempts.add(attempt_number);
      return listings[Math.min(polls++, listings.length - 1)];
    },
  },
  context: { repo: {}, runId: 1 },
  core: { error: (message) => errors.push(message), setFailed: () => { process.exitCode = 1; } },
  needs,
  attempt: 2,
  now: () => clock,
  sleep: async (ms) => { clock += ms; },
}).then(() => console.log(JSON.stringify({ errors, polls, clock, attempts: [...attempts] })));
"""


def _leg(shard, conclusion="success", status="completed"):
    return {"name": SELECTED.format(shard), "status": status, "conclusion": conclusion}


def _check(*listings, result="success"):
    completed = subprocess.run(
        ["node", "-e", HARNESS, str(CHECK), json.dumps({"result": result, "listings": listings})],
        capture_output=True,
        check=False,
        text=True,
    )
    assert completed.stdout, completed.stderr
    return completed.returncode == 0, json.loads(completed.stdout)


def test_every_successful_leg_passes_at_the_first_poll():
    passed, report = _check([_leg(1), _leg(2)])

    assert passed
    assert report["polls"] == 1


@pytest.mark.parametrize("conclusion", ["skipped", "cancelled", "failure", "timed_out"])
def test_a_leg_that_did_not_succeed_fails_at_once(conclusion):
    passed, report = _check([_leg(1), _leg(2, conclusion)])

    assert not passed
    assert report["errors"] == [f"Frontend unit tests (2): completed {conclusion}"]
    assert report["polls"] == 1


@pytest.mark.parametrize(
    ("listing", "state"),
    [
        ([_leg(1)], "missing"),
        ([_leg(1), _leg(2, None, "in_progress")], "in_progress"),
        ([_leg(1), _leg(2, None, "queued")], "queued"),
    ],
    ids=["missing", "in-progress", "queued"],
)
def test_a_leg_that_never_resolves_fails_after_a_bounded_wait(listing, state):
    passed, report = _check(listing)

    assert not passed
    assert report["errors"] == [f"Frontend unit tests (2): {state}"]
    assert 60_000 <= report["clock"] <= 180_000


def test_a_matrix_skipped_as_a_whole_does_not_stand_in_for_its_legs():
    skipped = {**_leg(1, "skipped"), "name": "Frontend unit tests (${{ matrix.shard }})"}

    assert not _check([skipped])[0]


def test_a_leg_the_jobs_api_reports_late_passes():
    passed, report = _check([_leg(1)], [_leg(1), _leg(2, None, "in_progress")], [_leg(1), _leg(2)])

    assert passed
    assert report["polls"] == 3


def test_a_partial_rerun_passes_on_the_carried_leg_and_the_rerun_leg():
    carried = {**_leg(1), "started_at": "2026-01-01T00:00:00Z"}
    rerun = {**_leg(2), "started_at": "2026-01-01T01:00:00Z"}

    passed, report = _check([carried, rerun])

    assert passed
    assert report["attempts"] == [2]


def test_a_matrix_job_the_diff_did_not_select_needs_no_legs():
    passed, report = _check([], result="skipped")

    assert passed
    assert report["polls"] == 0


def test_the_expected_legs_match_the_workflow():
    jobs = yaml.safe_load((GITHUB / "workflows/ci.yml").read_text())["jobs"]
    expected = json.loads(
        subprocess.check_output(
            [
                "node",
                "-p",
                "JSON.stringify(require(process.argv[1]).MATRIX_JOBS)",
                str(CHECK),
            ],
            text=True,
        )
    )

    matrices = {
        name: (re.sub(r" \(\$\{\{ matrix\.shard \}\}\)$", "", job["name"]), matrix["shard"])
        for name, job in jobs.items()
        if (matrix := job.get("strategy", {}).get("matrix"))
    }
    assert matrices == {
        name: (job["name"], list(range(1, job["legs"] + 1))) for name, job in expected.items()
    }
    assert set(matrices) <= set(jobs["ci-success"]["needs"])
