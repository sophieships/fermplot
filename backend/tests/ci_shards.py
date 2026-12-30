"""Pytest plugin that gives each CI shard whole test files before pytest collects.

``CI_SHARD=K/N`` replaces the test paths of the run with the files the longest-processing-time
split assigns to shard K, heaviest first. A run whose ``-m`` starts with a sharded marker divides
the test files under those paths that name it; any other run, such as the unit tests' ``not ...``,
divides them all. The split depends only on those files and their recorded seconds
(``tests.ci_shard_weights``). Every collection refuses a test whose file does not name its sharded
marker, because no shard would run it. ``CI_SHARD_DURATIONS_OUT`` records seconds by file.
"""

import json
import os
from collections import defaultdict
from pathlib import Path

import pytest

from tests.ci_shard_weights import recorded

SHARDED_MARKERS = ("integration", "synth")

# `tests.scientific_regression.report verify` runs on the first shard and needs this file's cases.
ANCHORED = "tests/test_scientific_regression.py"


def parse_shard(value):
    """Return ``(index, count)`` from ``K/N`` with 1 <= K <= N, refusing anything else."""
    index, separator, count = value.partition("/")
    if not (separator and index.isdigit() and count.isdigit() and 1 <= int(index) <= int(count)):
        raise ValueError(f"CI_SHARD must be K/N with 1 <= K <= N, got {value!r}")
    return int(index), int(count)


def files_under(args, patterns, marker):
    """Return the test files under ``args`` that name ``marker``, if any, refusing a missing path.

    With xdist, pytest reports a missing path as no tests collected, which the gate accepts.
    """
    files = set()
    for path in map(Path, args):
        if not path.exists():
            raise pytest.UsageError(f"CI_SHARD splits existing test files, and {path} is missing")
        files.update(
            (file for pattern in patterns for file in path.rglob(pattern))
            if path.is_dir()
            else [path]
        )
    return {str(file) for file in files if not marker or marker in file.read_text()}


def split(files, seconds, count):
    """Return the files of each shard, heaviest first. A file with no record weighs the mean."""
    mean = sum(seconds.values()) / len(seconds)
    weights = {path: seconds.get(path, mean) for path in files}
    loads, shards = [0.0] * count, [[] for _ in range(count)]
    for path in sorted(files, key=lambda path: (path != ANCHORED, -weights[path], path)):
        shard = 0 if path == ANCHORED else loads.index(min(loads))
        shards[shard].append(path)
        loads[shard] += weights[path]
    return shards


class _Recorder:
    def __init__(self, target):
        self.target = target
        self.seconds = defaultdict(float)

    def pytest_runtest_logreport(self, report):
        self.seconds[report.nodeid.split("::", 1)[0]] += report.duration

    def pytest_sessionfinish(self):
        record = {path: {"seconds": round(self.seconds[path], 2)} for path in sorted(self.seconds)}
        self.target.write_text(json.dumps(record, indent=1) + "\n")


def pytest_configure(config):
    """Narrow the run to its shard, here and in every xdist worker, and register the recorder."""
    if value := os.getenv("CI_SHARD"):
        index, count = parse_shard(value)
        word = config.option.markexpr.partition(" ")[0]
        marker = word if word in SHARDED_MARKERS else None
        files = files_under(config.args, config.getini("python_files"), marker)
        config.args[:] = split(files, recorded(), count)[index - 1]
    if (target := os.getenv("CI_SHARD_DURATIONS_OUT")) and not hasattr(config, "workerinput"):
        config.pluginmanager.register(_Recorder(Path(target)), "ci-shard-durations")


# Outermost: it sees the tests that pytest deselects by marker and the markers other hooks add.
@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_collection_modifyitems(items):
    """Refuse a test that carries a sharded marker its file does not name."""
    collected = list(items)
    result = yield
    for marker in SHARDED_MARKERS:
        for path in {item.path for item in collected if item.get_closest_marker(marker)}:
            if marker not in path.read_text():
                raise pytest.UsageError(f"{path}: name the {marker} marker, or no CI shard runs it")
    return result
