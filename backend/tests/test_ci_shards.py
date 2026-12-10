"""CI shards split whole test files so that together they run every test exactly once."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests import ci_shards
from tests.ci_shards import ANCHORED, assign, parse_shard

BACKEND = Path(__file__).resolve().parents[1]
FILES = ["tests/test_assay_csv.py", "tests/test_core_selection.py", "tests/test_ci_shards.py"]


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


def _collected(*paths, **env):
    output = _pytest("--collect-only", *(paths or FILES), **env)
    return [line for line in output.splitlines() if "::" in line]


def test_the_shards_together_collect_every_test_once_and_never_split_a_file(tmp_path):
    targets = [tmp_path / name for name in ("first.json", "second.json")]
    shards = [
        _collected(CI_SHARD=f"{index}/2", CI_SHARD_SPLIT_OUT=str(target))
        for index, target in enumerate(targets, start=1)
    ]
    full_collection = _collected()

    assert sorted(shards[0] + shards[1]) == sorted(full_collection)
    files = [{nodeid.split("::")[0] for nodeid in shard} for shard in shards]
    assert files[0] and files[1] and not files[0] & files[1]
    assert targets[0].read_bytes() == targets[1].read_bytes()
    record = json.loads(targets[0].read_text())
    assert record["shard_count"] == 2
    assert record["test_count"] == len(full_collection)


def test_the_split_record_changes_when_a_different_case_in_the_same_file_is_collected(tmp_path):
    target = tmp_path / "split.json"
    records = []
    for case in ("reads_rows_and_metadata", "supports_timestamp_anchor"):
        _pytest(
            "--collect-only", FILES[0], "-k", case, CI_SHARD="1/2", CI_SHARD_SPLIT_OUT=str(target)
        )
        records.append(json.loads(target.read_text()))

    first, second = records
    assert first["test_count"] == second["test_count"] == 1
    assert first["assignment_sha256"] == second["assignment_sha256"]
    assert first["collection_sha256"] != second["collection_sha256"]


def test_bounded_integration_shards_cover_the_filtered_gate_collection(tmp_path):
    paths = ("tests/test_pilot_fedbatch.py", "tests/test_scientific_regression.py")
    args = (*paths, "-m", "integration and not scale and not conformance_sweep")
    env = {"CORE_ONLY_TEST_PATHS": paths[0]}
    unsharded = _collected(*args, **env)
    shards = []
    for index in (1, 2):
        record = tmp_path / f"split-{index}.json"
        shards.append(
            _collected(*args, **env, CI_SHARD=f"{index}/2", CI_SHARD_SPLIT_OUT=str(record))
        )
        assert json.loads(record.read_text())["test_count"] == len(unsharded)

    assert shards[0] and shards[1]
    assert sorted(shards[0] + shards[1]) == sorted(unsharded)


def test_a_shard_records_the_seconds_and_tests_of_each_file_it_ran(tmp_path):
    target = tmp_path / "durations.json"
    summary = _pytest(FILES[0], CI_SHARD_DURATIONS_OUT=str(target)).splitlines()[-1]

    record = json.loads(target.read_text())
    assert list(record) == [FILES[0]]
    assert summary.startswith(f"{record[FILES[0]]['tests']} passed")
    assert record[FILES[0]]["seconds"] > 0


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
