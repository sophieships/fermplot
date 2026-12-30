"""Pytest plugin that gives each CI shard whole test files before pytest collects.

``CI_SHARD=K/N`` replaces the test paths of the run with the files the longest-processing-time
split assigns to shard K, heaviest first. The split divides every test file under those paths,
marked or not, so no file is left out, and it depends only on the file list and ``DURATIONS``,
the recorded seconds of each file. ``CI_SHARD_DURATIONS_OUT`` records seconds by file;
``python -m tests.ci_shards merge`` rewrites ``DURATIONS`` from those records.
"""

import json
import os
import sys
from collections import defaultdict
from pathlib import Path

DURATIONS = Path(__file__).with_name(
    os.getenv("CI_SHARD_DURATIONS_FILE", "integration-durations.json")
)
# What a file adds to a shard before its first test.
IMPORT_SECONDS = 0.1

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


def files_under(args, patterns):
    """Return the files pytest would collect from ``args``, keeping a path that is no directory."""
    return {
        str(path)
        for arg in map(Path, args)
        for path in (
            (file for pattern in patterns for file in arg.rglob(pattern)) if arg.is_dir() else [arg]
        )
    }


def split(files, recorded, marker, count):
    """Return the files of each shard, heaviest first.

    A file with no record weighs the mean if its text names ``marker``, else only its import.
    """
    mean = sum(recorded.values()) / len(recorded)

    def weight(path):
        file = Path(path)
        named = not file.is_file() or marker in file.read_text(encoding="utf-8")
        return IMPORT_SECONDS + recorded.get(path, mean if named else 0)

    weights = {path: weight(path) for path in files}
    loads, shards = [0.0] * count, [[] for _ in range(count)]
    for path in sorted(files, key=lambda path: (path not in ANCHORED, -weights[path], path)):
        shard = 0 if path in ANCHORED else loads.index(min(loads))
        shards[shard].append(path)
        loads[shard] += weights[path]
    return shards


# The short keys keep DURATIONS under the repository's file-size cap.
def _key(path):
    return path.removeprefix("tests/").removesuffix(".py")


def _recorded():
    return {
        f"tests/{key}.py": seconds for key, seconds in json.loads(DURATIONS.read_text()).items()
    }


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
        files = files_under(config.args, config.getini("python_files"))
        marker = config.option.markexpr.partition(" ")[0]
        config.args[:] = split(files, _recorded(), marker, count)[index - 1]
    if (target := os.getenv("CI_SHARD_DURATIONS_OUT")) and not hasattr(config, "workerinput"):
        config.pluginmanager.register(_Recorder(Path(target)), "ci-shard-durations")


def merge(paths):
    """Write each file's mean seconds over the shard records in ``paths`` that have it.

    Records from several runs average out the runners' differing speeds.
    """
    seconds = defaultdict(list)
    for path in paths:
        for file, entry in json.loads(Path(path).read_text()).items():
            seconds[file].append(entry["seconds"])
    lines = [
        f"{json.dumps(_key(file))}: {sum(values) / len(values):.2f}"
        for file, values in sorted(seconds.items())
    ]
    DURATIONS.write_text("{\n" + ",\n".join(lines) + "\n}\n")
    print(f"{DURATIONS.name}: {len(lines)} files from {len(paths)} shard records")


if __name__ == "__main__":
    if sys.argv[1:2] != ["merge"] or len(sys.argv) < 3:
        sys.exit("usage: python -m tests.ci_shards merge SHARD_RECORD.json...")
    merge(sys.argv[2:])
