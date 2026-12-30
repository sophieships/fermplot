"""CI shards split whole test files so that together they run every test exactly once."""

import json
import os
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree

import pytest

from tests import ci_shards
from tests.ci_shards import ANCHORED, files_under, parse_shard, split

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


def test_every_test_file_of_the_repository_is_in_exactly_one_shard(monkeypatch):
    monkeypatch.chdir(BACKEND)
    expected = sorted(
        str(path)
        for path in Path("tests").rglob("*.py")
        if path.name.startswith("test_") or path.name.endswith("_test.py")
    )

    files = files_under(["tests"], ["test_*.py", "*_test.py"])
    shards = split(files, ci_shards._recorded(), "integration", 8)

    assert sorted(path for shard in shards for path in shard) == expected
    assert set(shards[0]) >= ANCHORED


def test_the_shards_run_and_time_every_core_and_selected_test_once(tmp_path):
    core = "tests/test_audit_context_middleware.py"
    selected = "tests/test_assay_csv.py"
    record, cases = {}, []
    for index in (1, 2):
        target = tmp_path / f"durations-{index}.json"
        junit = tmp_path / f"report-{index}.xml"
        _pytest(
            core,
            selected,
            "-n1",
            f"--junitxml={junit}",
            CORE_ONLY_TEST_PATHS=core,
            CI_SHARD=f"{index}/2",
            CI_SHARD_DURATIONS_OUT=str(target),
        )
        shard = json.loads(target.read_text())
        assert shard and record.keys().isdisjoint(shard)
        record.update(shard)
        cases.extend(ElementTree.parse(junit).findall(".//testcase"))

    assert set(record) == {core, selected}
    assert record[selected]["seconds"] > 0
    names = [(case.get("classname"), case.get("name")) for case in cases]
    assert len(names) == len(set(names))
    assert [name for module, name in names if module == "tests.test_audit_context_middleware"] == [
        "test_handler_log_uses_the_response_request_id"
    ]


def test_the_split_balances_seconds_and_starts_each_shard_with_its_heaviest_file(tmp_path):
    new = tmp_path / "test_new.py"
    new.write_text("pytestmark = pytest.mark.integration\n")
    units = [tmp_path / f"test_unit_{n}.py" for n in range(6)]
    for unit in units:
        unit.write_text("def test_unit(): pass\n")
    recorded = {
        "tests/test_slow.py": 90.0,
        "tests/test_quick.py": 20.0,
        "tests/test_brief.py": 10.0,
    }
    files = {*recorded, *ANCHORED, str(new), *map(str, units)}

    shards = split(files, recorded, "integration", 4)

    assert set(shards[0]) >= ANCHORED
    assert ["tests/test_slow.py"] in shards
    # No record: the marked file weighs the mean of 40 s, and the unit files fill the gaps.
    assert next(shard[0] for shard in shards if str(new) in shard) == str(new)
    assert "tests/test_quick.py" not in next(shard for shard in shards if str(new) in shard)
    assert sorted(path for shard in shards for path in shard) == sorted(files)


def test_merging_runs_weighs_each_file_over_the_runs_that_have_it(tmp_path, monkeypatch):
    monkeypatch.setattr(ci_shards, "DURATIONS", tmp_path / "durations.json")
    runs = [
        {"tests/test_steady.py": 10.0, "tests/contract_conformance/test_grown.py": 2.0},
        {"tests/test_steady.py": 20.0, "tests/contract_conformance/test_grown.py": 4.0},
        {"tests/test_steady.py": 60.0, "tests/test_new.py": 5.0},
    ]
    records = []
    for index, run in enumerate(runs):
        # Every run names its records alike, so each keeps its own directory.
        records.append(tmp_path / str(index) / "integration-durations-1.json")
        records[-1].parent.mkdir()
        records[-1].write_text(json.dumps({path: {"seconds": s} for path, s in run.items()}))

    ci_shards.merge(records)

    assert ci_shards._recorded() == {
        "tests/test_steady.py": 30.0,
        "tests/contract_conformance/test_grown.py": 3.0,
        "tests/test_new.py": 5.0,
    }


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
            {"name": f"integration-durations-{shard}", "expired": shard in expired}
            for shard in kept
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
def test_a_train_without_the_durations_of_one_shard_is_incomplete(state, shard):
    assert _choose_runs([_train(2, shards=8, **{state: (shard,)}), _train(1)])[0] == [1]


@pytest.mark.parametrize("runs", [[], [1], [2, 1]])
def test_fewer_than_three_complete_train_runs_are_all_used(runs):
    assert _choose_runs([_train(run_id) for run_id in runs])[0] == runs


@pytest.mark.parametrize("value", ["0/3", "4/3", "1", "a/3", "1/0"])
def test_a_shard_outside_one_to_its_count_is_refused(value):
    with pytest.raises(ValueError, match="CI_SHARD"):
        parse_shard(value)
