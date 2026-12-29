"""CI shards split whole test files so that together they run every test exactly once."""

import json
import os
import subprocess
import sys
from itertools import permutations
from pathlib import Path
from xml.etree import ElementTree

import pytest

from tests import ci_shards
from tests.ci_shards import ANCHORED, assign, parse_shard

pytestmark = [pytest.mark.tooling, pytest.mark.tooling_tree]

BACKEND = Path(__file__).resolve().parents[1]


def _pytest(*args, **env):
    clean = {
        key: value
        for key, value in os.environ.items()
        if key
        not in {
            "TEST_DATABASE_URL",
            "TEST_MIGRATION_DATABASE_URL",
            "PYTEST_ADDOPTS",
            "CORE_ONLY_TEST_PATHS",
        }
        and not key.startswith(("PYTEST_XDIST", "CI_SHARD"))
    }
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", *args],
        cwd=BACKEND,
        env={**clean, **env},
        capture_output=True,
        check=True,
        text=True,
        timeout=120,
    ).stdout


@pytest.fixture
def collect_shard(tmp_path):
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_scientific_regression.py").write_text(
        "import pytest\n"
        "@pytest.mark.integration\n"
        "def test_profile(): pass\n"
        "@pytest.mark.integration\n"
        "@pytest.mark.scale\n"
        "def test_scale(): pass\n"
    )
    (tests / "test_reads.py").write_text(
        "from pytest import mark\n"
        "@mark.integration\n"
        "@mark.core\n"
        "@mark.parametrize('sample', [1, 2])\n"
        "def test_visible(sample): pass\n"
        "@mark.integration\n"
        "def test_unselected(): pass\n"
        "@mark.core\n"
        "def test_unit(): pass\n"
    )

    def collect(index, *args):
        target = tmp_path / f"split-{index}.json"
        output = _pytest(
            "--noconftest",
            "-p",
            "tests.ci_shards",
            "-p",
            "tests.core_selection",
            "--rootdir",
            str(tmp_path),
            "--collect-only",
            str(tests),
            "-m",
            "integration and not scale and not conformance_sweep",
            *args,
            CORE_ONLY_TEST_PATHS=os.path.relpath(tests / "test_reads.py", BACKEND),
            CI_SHARD=f"{index}/2",
            CI_SHARD_SPLIT_OUT=str(target),
        )
        return [line for line in output.splitlines() if "::" in line], json.loads(
            target.read_text()
        )

    return collect


def test_shards_partition_the_filtered_collection_by_file(collect_shard):
    first, record = collect_shard(1)
    second, other = collect_shard(2)

    assert first == ["tests/test_scientific_regression.py::test_profile"]
    assert second == [
        "tests/test_reads.py::test_visible[1]",
        "tests/test_reads.py::test_visible[2]",
    ]
    assert record == other
    assert record["shard_count"] == 2
    assert record["test_count"] == 3


def test_the_split_fingerprints_the_cases_even_when_the_file_assignment_is_unchanged(collect_shard):
    _, first = collect_shard(2, "-k", "profile or visible[1]")
    _, second = collect_shard(2, "-k", "profile or visible[2]")

    assert first["test_count"] == second["test_count"] == 2
    assert first["assignment_sha256"] == second["assignment_sha256"]
    assert first["collection_sha256"] != second["collection_sha256"]


def test_the_repository_records_durations_for_core_and_selected_tests(tmp_path):
    core = "tests/test_command_responses.py"
    selected = "tests/test_assay_csv.py"
    record, cases, splits = {}, [], []
    for index in (1, 2):
        target = tmp_path / f"durations-{index}.json"
        junit = tmp_path / f"report-{index}.xml"
        split = tmp_path / f"split-{index}.json"
        _pytest(
            core,
            selected,
            f"--junitxml={junit}",
            CORE_ONLY_TEST_PATHS=core,
            CI_SHARD=f"{index}/2",
            CI_SHARD_DURATIONS_OUT=str(target),
            CI_SHARD_SPLIT_OUT=str(split),
        )
        shard = json.loads(target.read_text())
        assert shard and record.keys().isdisjoint(shard)
        record.update(shard)
        cases.extend(ElementTree.parse(junit).findall(".//testcase"))
        splits.append(json.loads(split.read_text()))

    assert splits[0] == splits[1]
    assert splits[0]["test_count"] == len(cases)
    assert splits[0]["shard_count"] == 2
    assert set(record) == {core, selected}
    assert record[core]["tests"] == 1
    assert record[selected]["seconds"] > 0
    assert [
        case.get("name")
        for case in cases
        if case.get("classname") == "tests.test_command_responses"
    ] == ["test_a_refusal_detail_starts_with_its_own_code_over_a_context_code"]
    assert record[selected]["tests"] == len(cases) - 1


def test_the_split_balances_recorded_seconds_and_keeps_the_scientific_files_on_the_first_shard():
    seconds_per_test = {
        "tests/test_slow.py": 30.0,
        "tests/test_grown.py": 1.0,
        **{f"tests/test_quick_{n}.py": 1.0 for n in range(4)},
    }
    tests = dict.fromkeys(seconds_per_test, 10) | dict.fromkeys(ANCHORED, 1)
    tests["tests/test_slow.py"] = 3
    tests["tests/test_grown.py"] = 80
    tests["tests/test_unrecorded.py"] = 2

    shards = assign(tests, seconds_per_test, 3)

    def alone(path):
        return [other for other, shard in shards.items() if shard == shards[path]] == [path]

    assert {shards[path] for path in ANCHORED} == {1}
    assert alone("tests/test_slow.py")
    assert alone("tests/test_grown.py")
    assert assign(tests, seconds_per_test, 3) == shards


def test_merged_records_give_each_file_its_mean_seconds_per_test_over_every_run(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(ci_shards, "DURATIONS", tmp_path / "durations.json")
    first, second = tmp_path / "1.json", tmp_path / "2.json"
    first.write_text(
        json.dumps(
            {
                "tests/test_a.py": {"seconds": 6.0, "tests": 4},
                "tests/contract_conformance/test_b.py": {"seconds": 3.0, "tests": 1},
            }
        )
    )
    second.write_text(
        json.dumps({"tests/contract_conformance/test_b.py": {"seconds": 1.0, "tests": 1}})
    )

    ci_shards.merge([first, second])

    assert ci_shards._recorded() == {
        "tests/test_a.py": 1.5,
        "tests/contract_conformance/test_b.py": 2.0,
    }


def test_merging_runs_weighs_each_file_over_the_runs_that_have_it(tmp_path, monkeypatch):
    monkeypatch.setattr(ci_shards, "DURATIONS", tmp_path / "durations.json")
    runs = [
        {"tests/test_steady.py": (10.0, 10), "tests/test_grown.py": (2.0, 1)},
        {"tests/test_steady.py": (20.0, 10), "tests/test_grown.py": (4.0, 4)},
        {"tests/test_steady.py": (60.0, 10), "tests/test_new.py": (5.0, 1)},
        {"tests/test_empty.py": (0.0, 0)},
    ]
    records = []
    for index, run in enumerate(runs):
        # Every run names its records alike, so each keeps its own directory.
        record = tmp_path / str(index) / "integration-durations-1.json"
        record.parent.mkdir()
        record.write_text(
            json.dumps({path: {"seconds": s, "tests": n} for path, (s, n) in run.items()})
        )
        records.append(record)

    ci_shards.merge(records)

    assert ci_shards._recorded() == {
        "tests/test_steady.py": 3.0,
        "tests/test_grown.py": 1.2,
        "tests/test_new.py": 5.0,
    }


def test_the_order_of_the_records_never_changes_the_weights(tmp_path, monkeypatch):
    # Added in this order the seconds sum to 0.6000000000000001, and in reverse to 0.6.
    seconds = [0.1, 0.2, 0.3]
    records = []
    for index, value in enumerate(seconds):
        records.append(tmp_path / f"{index}.json")
        records[-1].write_text(
            json.dumps({"tests/test_a.py": {"seconds": value, "tests": 8 if index else 24}})
        )
    merged = []
    for order in permutations(records):
        monkeypatch.setattr(ci_shards, "DURATIONS", tmp_path / "durations.json")
        ci_shards.merge(order)
        merged.append((tmp_path / "durations.json").read_text())

    assert len(set(merged)) == 1


CHOOSE_HARNESS = """
const { chooseRuns } = require(process.argv[1]);
const { pages, jobs, artifacts } = JSON.parse(process.argv[2]);
const read = [];
const actions = { listJobsForWorkflowRun: 'jobs', listWorkflowRunArtifacts: 'artifacts' };
const paginate = async (route, { run_id }) => {
  if (route === 'jobs') return jobs[run_id];
  read.push(run_id);
  return artifacts[run_id];
};
paginate.iterator = async function* () { for (const data of pages) yield { data }; };
chooseRuns({ github: { paginate, rest: { actions } }, context: { repo: {} } })
  .then((chosen) => console.log(JSON.stringify({ chosen, read })));
"""


def _choose_runs(*pages):
    """Return the chosen run ids and those whose artifacts were listed."""
    listings = {
        name: {run["id"]: run.pop(name) for page in pages for run in page}
        for name in ("jobs", "artifacts")
    }
    script = BACKEND.parent / ".github/actions/previous-durations/choose.cjs"
    payload = json.dumps({"pages": pages, **listings})
    report = json.loads(
        subprocess.check_output(["node", "-e", CHOOSE_HARNESS, str(script), payload], text=True)
    )
    return report["chosen"], report["read"]


def _train(run_id, *, branch="train/abc", shards=3, lost=(), expired=()):
    kept = [shard for shard in range(1, shards + 1) if shard not in lost]
    return {
        "id": run_id,
        "head_branch": branch,
        "jobs": [{"name": "Backend (unit, security, docs)"}]
        + [{"name": f"Backend integration ({shard})"} for shard in range(1, shards + 1)],
        "artifacts": [
            {"name": f"integration-{kind}-{shard}", "expired": shard in expired}
            for shard in kept
            for kind in ("durations", "split")
        ],
    }


def test_the_durations_come_from_the_newest_three_complete_train_runs():
    chosen, read = _choose_runs(
        [_train(8, branch="feature"), _train(7), _train(6, shards=0)],
        [_train(5, expired=(1, 2, 3)), _train(4, shards=8), _train(3), _train(2)],
    )

    assert chosen == [7, 4, 3]
    assert read == [7, 6, 5, 4, 3]


@pytest.mark.parametrize("state", ["lost", "expired"])
@pytest.mark.parametrize("shard", [1, 8])
def test_a_train_without_both_artifacts_of_one_shard_is_incomplete(state, shard):
    assert _choose_runs([_train(2, shards=8, **{state: (shard,)}), _train(1)])[0] == [1]


@pytest.mark.parametrize("runs", [[], [1], [2, 1]])
def test_fewer_than_three_complete_train_runs_are_all_used(runs):
    assert _choose_runs([_train(run_id) for run_id in runs])[0] == runs


@pytest.mark.parametrize("value", ["0/3", "4/3", "1", "a/3", "1/0"])
def test_a_shard_outside_one_to_its_count_is_refused(value):
    with pytest.raises(ValueError, match="CI_SHARD"):
        parse_shard(value)


def _check_splits(root, count):
    script = BACKEND.parent / "scripts" / "check_integration_splits.py"
    return subprocess.run(
        [sys.executable, str(script), str(root), str(count)],
        capture_output=True,
        check=False,
        text=True,
        timeout=30,
    )


def _write_split(root, index, record):
    folder = root / f"integration-split-{index}"
    folder.mkdir(parents=True)
    (folder / f"integration-split-{index}.json").write_text(json.dumps(record) + "\n")


def test_ci_success_accepts_only_one_identical_split_from_every_shard(tmp_path):
    record = {"shard_count": 2, "test_count": 5, "collection_sha256": "a", "assignment_sha256": "b"}
    _write_split(tmp_path / "same", 1, record)
    _write_split(tmp_path / "same", 2, record)
    _write_split(tmp_path / "differ", 1, record)
    _write_split(tmp_path / "differ", 2, record | {"assignment_sha256": "c"})
    _write_split(tmp_path / "missing", 1, record)

    assert _check_splits(tmp_path / "same", 2).returncode == 0
    assert "disagree" in _check_splits(tmp_path / "differ", 2).stderr
    assert "Expected 2 integration splits" in _check_splits(tmp_path / "missing", 2).stderr
