"""CI shards split whole test files so that together they run every test exactly once."""

import json
import os
import subprocess
import sys
from itertools import groupby
from pathlib import Path
from xml.etree import ElementTree

import pytest

from tests import ci_shard_weights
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


@pytest.mark.parametrize(
    ("marker", "count"), [("integration", 8), (None, 2)], ids=["integration", "unit"]
)
def test_every_file_a_run_selects_is_in_exactly_one_shard(monkeypatch, marker, count):
    monkeypatch.chdir(BACKEND)
    expected = sorted(
        str(path)
        for path in Path("tests").rglob("*.py")
        if (path.name.startswith("test_") or path.name.endswith("_test.py"))
        and (marker is None or marker in path.read_text())
    )

    files = files_under(["tests"], ["test_*.py", "*_test.py"], marker)
    shards = split(files, ci_shard_weights.recorded(), count)

    assert sorted(path for shard in shards for path in shard) == expected
    assert ANCHORED in shards[0]


def test_a_run_that_only_excludes_markers_splits_files_that_name_none(tmp_path):
    for name in ("first", "second"):
        (tmp_path / f"test_{name}.py").write_text(f"def test_{name}(): pass\n")

    listings = [
        _pytest(
            *("-p", "tests.ci_shards", "--rootdir", str(tmp_path), "--collect-only"),
            *("-m", "not integration", str(tmp_path)),
            CI_SHARD=f"{index}/2",
        )
        for index in (1, 2)
    ]

    assert ["::test_first" in listing for listing in listings] == [True, False]
    assert ["::test_second" in listing for listing in listings] == [False, True]


def test_a_shard_of_a_directory_collects_its_own_files_heaviest_first(monkeypatch):
    monkeypatch.chdir(BACKEND)
    weights = json.loads((BACKEND / "tests/synth-durations.json").read_text())
    seconds = {f"tests/{key}.py": value for key, value in weights.items()}
    shard = split(files_under(["tests"], ["test_*.py"], "synth"), seconds, 3)[1]

    listing = _pytest(
        *("tests", "--collect-only", "-m", "synth and not integration"),
        CI_SHARD="2/3",
        CI_SHARD_DURATIONS_FILE="synth-durations.json",
    )

    collected = [line.split("::")[0] for line in listing.splitlines() if "::" in line]
    files = [path for path, _ in groupby(collected)]
    assert files == [path for path in shard if path in files]
    assert set(shard) & set(seconds) <= set(files)


@pytest.mark.parametrize("directory", [True, False], ids=["directory", "files"])
def test_a_shard_without_a_file_reports_that_it_collected_no_tests(tmp_path, directory):
    file = tmp_path / "test_only.py"
    file.write_text("def test_only(): pass\n")

    with pytest.raises(subprocess.CalledProcessError) as error:
        _pytest(
            *("-p", "tests.ci_shards", "--rootdir", str(tmp_path)),
            str(tmp_path if directory else file),
            CI_SHARD="2/2",
        )

    assert error.value.returncode == pytest.ExitCode.NO_TESTS_COLLECTED


def test_a_file_named_twice_runs_once(tmp_path):
    file = tmp_path / "test_only.py"
    file.write_text("def test_only(): pass\n")

    output = _pytest(
        *("-p", "tests.ci_shards", "--rootdir", str(tmp_path), str(tmp_path), str(file)),
        CI_SHARD="1/1",
    )

    assert "1 passed" in output


@pytest.mark.parametrize("index", [1, 2])
def test_every_shard_refuses_a_missing_test_path(index):
    with pytest.raises(subprocess.CalledProcessError) as error:
        _pytest("tests/test_assay_csv.py", "tests/test_missing.py", "-n1", CI_SHARD=f"{index}/2")

    assert error.value.returncode == pytest.ExitCode.USAGE_ERROR
    assert "tests/test_missing.py is missing" in error.value.stderr


@pytest.mark.parametrize(
    ("decorator", "conftest"),
    [
        ("from shared_marks import database\n@database\n", ""),
        (
            "",
            "def pytest_collection_modifyitems(items): items[0].add_marker('integration')\n",
        ),
    ],
    ids=["imported", "added-by-a-hook"],
)
def test_collection_refuses_a_marked_test_whose_file_does_not_name_the_marker(
    tmp_path, decorator, conftest
):
    (tmp_path / "shared_marks.py").write_text("import pytest\ndatabase = pytest.mark.integration\n")
    (tmp_path / "conftest.py").write_text(conftest)
    (tmp_path / "test_hidden.py").write_text(f"{decorator}def test_query(): pass\n")

    with pytest.raises(subprocess.CalledProcessError) as error:
        _pytest(
            *("-p", "tests.ci_shards", "--rootdir", str(tmp_path)),
            *("-m", "not integration", str(tmp_path)),
        )

    assert "test_hidden.py: name the integration marker" in error.value.stderr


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


@pytest.mark.parametrize("workers", [0, 2])
def test_a_record_counts_the_time_of_a_subtest_once(tmp_path, workers):
    (tmp_path / "conftest.py").write_text(
        "import pytest\n"
        "@pytest.hookimpl(wrapper=True)\n"
        "def pytest_runtest_makereport(call):\n"
        "    report = yield\n"
        "    report.duration = {'setup': 1, 'call': 10, 'teardown': 100}[call.when]\n"
        "    return report\n"
    )
    for name, failing in (("mixed", 1), ("passing", None)):
        (tmp_path / f"test_{name}.py").write_text(
            f"def test_{name}(subtests):\n"
            "    for index in range(3):\n"
            "        with subtests.test(f'part {index}'):\n"
            f"            assert index != {failing}\n"
            "def test_plain(): pass\n"
        )
    target = tmp_path / "durations.json"

    with pytest.raises(subprocess.CalledProcessError) as error:
        _pytest(
            *("-p", "tests.ci_shards", "--rootdir", str(tmp_path), f"-n{workers}", str(tmp_path)),
            CI_SHARD_DURATIONS_OUT=str(target),
        )

    assert error.value.returncode == pytest.ExitCode.TESTS_FAILED
    assert "test_mixed [part 1]" in error.value.stdout
    assert "5 subtests passed" in error.value.stdout
    record = json.loads(target.read_text())
    assert {Path(path).name: entry["seconds"] for path, entry in record.items()} == {
        "test_mixed.py": 222,
        "test_passing.py": 222,
    }


@pytest.mark.parametrize("workers", [0, 2])
def test_a_shard_without_its_weights_fails_instead_of_reporting_no_tests(tmp_path, workers):
    (tmp_path / "test_only.py").write_text("def test_only(): pass\n")

    with pytest.raises(subprocess.CalledProcessError) as error:
        _pytest(
            *("-p", "tests.ci_shards", "--rootdir", str(tmp_path), f"-n{workers}", str(tmp_path)),
            CI_SHARD="2/2",
            CI_SHARD_DURATIONS_FILE="missing-durations.json",
        )

    assert error.value.returncode != pytest.ExitCode.NO_TESTS_COLLECTED
    assert "missing-durations.json" in error.value.stderr


def test_the_split_balances_seconds_and_starts_each_shard_with_its_heaviest_file():
    recorded = {
        "tests/test_slow.py": 90.0,
        "tests/test_quick.py": 20.0,
        "tests/test_brief.py": 10.0,
    }
    files = {*recorded, ANCHORED, "tests/test_new.py"}

    # A file with no record weighs the mean, 40 s.
    assert split(files, recorded, 3) == [
        [ANCHORED, "tests/test_quick.py"],
        ["tests/test_slow.py"],
        ["tests/test_new.py", "tests/test_brief.py"],
    ]


def test_merging_runs_weighs_each_file_over_the_runs_that_have_it(tmp_path, monkeypatch):
    monkeypatch.setattr(ci_shard_weights, "DURATIONS", tmp_path / "durations.json")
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

    ci_shard_weights.merge(records)

    assert ci_shard_weights.recorded() == {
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
        "jobs": [{"name": "Backend (types, security, docs)"}]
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
