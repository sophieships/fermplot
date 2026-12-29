"""Pytest plugin that splits a run into balanced shards of whole test files.

``CI_SHARD=K/N`` keeps the files the longest-processing-time split assigns to shard K.
Each file weighs its recorded seconds per test in ``DURATIONS`` times the tests collected
now; a file with no record weighs the mean. ``CI_SHARD_SPLIT_OUT`` records the full
collection and assignment fingerprints. ``CI_SHARD_DURATIONS_OUT`` records seconds and
test counts by file; ``python -m tests.ci_shards merge`` rewrites ``DURATIONS`` from them.
"""

import json
import os
import sys
from collections import Counter, defaultdict
from hashlib import sha256
from math import fsum
from pathlib import Path

import pytest

DURATIONS = Path(__file__).with_name(
    os.getenv("CI_SHARD_DURATIONS_FILE", "integration-durations.json")
)

# `tests.scientific_regression.report verify` needs every case of one invocation in one
# output directory, so these files share the first shard, which runs the verify.
ANCHORED = frozenset(
    {"tests/test_scientific_regression.py", "tests/test_scientific_regression_contract.py"}
)


def parse_shard(value):
    """Return ``(index, count)`` from ``K/N`` with 1 <= K <= N, refusing anything else."""
    index, separator, count = value.partition("/")
    if not (separator and index.isdigit() and count.isdigit() and 1 <= int(index) <= int(count)):
        raise ValueError(f"CI_SHARD must be K/N with 1 <= K <= N, got {value!r}")
    return int(index), int(count)


def assign(tests_per_file, seconds_per_test, count):
    """Return the shard index, from 1, of every file in ``tests_per_file``."""
    mean = sum(seconds_per_test.values()) / len(seconds_per_test) if seconds_per_test else 1.0

    def weight(path):
        return seconds_per_test.get(path, mean) * tests_per_file[path]

    loads = [0.0] * count
    shards = {}
    for path in sorted(ANCHORED & tests_per_file.keys()):
        shards[path] = 1
        loads[0] += weight(path)
    rest = sorted(tests_per_file.keys() - ANCHORED, key=lambda path: (-weight(path), path))
    for path in rest:
        lightest = min(range(count), key=lambda shard: (loads[shard], shard))
        shards[path] = lightest + 1
        loads[lightest] += weight(path)
    return shards


def _file(nodeid):
    return nodeid.split("::", 1)[0]


# The short keys keep DURATIONS under the repository's file-size cap.
def _key(path):
    return path.removeprefix("tests/").removesuffix(".py")


def _recorded():
    if not DURATIONS.is_file():
        return {}
    return {
        f"tests/{key}.py": seconds for key, seconds in json.loads(DURATIONS.read_text()).items()
    }


def _fingerprint(values):
    return sha256(json.dumps(sorted(values)).encode()).hexdigest()


# trylast: the split must weigh only the tests the marker expression kept.
@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config, items):
    """Deselect the tests of files another shard runs."""
    value = os.getenv("CI_SHARD", "")
    if not value:
        return
    index, count = parse_shard(value)
    nodeids = [item.nodeid for item in items]
    shards = assign(Counter(map(_file, nodeids)), _recorded(), count)
    if target := os.getenv("CI_SHARD_SPLIT_OUT"):
        record = {
            "shard_count": count,
            "test_count": len(nodeids),
            "collection_sha256": _fingerprint(nodeids),
            "assignment_sha256": _fingerprint(shards.items()),
        }
        payload = json.dumps(record) + "\n"
        if hasattr(config, "workerinput"):
            config.workeroutput["ci_shard_split"] = payload
        else:
            Path(target).write_text(payload)

    kept, deselected = [], []
    for item in items:
        (kept if shards[_file(item.nodeid)] == index else deselected).append(item)
    if deselected:
        config.hook.pytest_deselected(items=deselected)
        items[:] = kept


class _SplitRecorder:
    def __init__(self, target):
        self.target = target
        self.records = set()

    @pytest.hookimpl(optionalhook=True)
    def pytest_testnodedown(self, node, error):
        if error is None and (record := node.workeroutput.get("ci_shard_split")) is not None:
            self.records.add(record)

    def pytest_sessionfinish(self):
        if len(self.records) > 1:
            pytest.exit(
                "xdist workers used different CI shard splits",
                returncode=pytest.ExitCode.TESTS_FAILED,
            )
        if self.records:
            self.target.write_text(self.records.pop())


class _Recorder:
    def __init__(self, target):
        self.target = target
        self.seconds = defaultdict(float)
        self.tests = Counter()

    def pytest_runtest_logreport(self, report):
        path = _file(report.nodeid)
        self.seconds[path] += report.duration
        if report.when == "setup":
            self.tests[path] += 1

    def pytest_sessionfinish(self):
        record = {
            path: {"seconds": round(self.seconds[path], 2), "tests": self.tests[path]}
            for path in sorted(self.seconds)
        }
        self.target.write_text(json.dumps(record, indent=1) + "\n")


def pytest_configure(config):
    """Register the requested shard recorders in the controller."""
    if hasattr(config, "workerinput"):
        return
    if target := os.getenv("CI_SHARD_SPLIT_OUT"):
        config.pluginmanager.register(_SplitRecorder(Path(target)), "ci-shard-split")
    if target := os.getenv("CI_SHARD_DURATIONS_OUT"):
        config.pluginmanager.register(_Recorder(Path(target)), "ci-shard-durations")


def merge(paths):
    """Write each file's seconds per test over every shard record in ``paths``.

    Records from several runs average out the runners' differing speeds. ``fsum`` makes the
    result independent of the order of ``paths``, so equal records always split alike.
    """
    seconds, tests = defaultdict(list), Counter()
    for path in paths:
        for file, entry in json.loads(Path(path).read_text()).items():
            seconds[file].append(entry["seconds"])
            tests[file] += entry["tests"]
    lines = [
        f"{json.dumps(_key(file))}: {fsum(seconds[file]) / tests[file]:.2f}"
        for file in sorted(tests)
        if tests[file]
    ]
    DURATIONS.write_text("{\n" + ",\n".join(lines) + "\n}\n")
    print(f"{DURATIONS.name}: {len(lines)} files from {len(paths)} shard records")


if __name__ == "__main__":
    if sys.argv[1:2] != ["merge"] or len(sys.argv) < 3:
        sys.exit("usage: python -m tests.ci_shards merge SHARD_RECORD.json...")
    merge(sys.argv[2:])
