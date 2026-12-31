"""The recorded seconds of each test file, which weigh the CI shard split.

``python3 -m tests.ci_shard_weights SHARD_RECORD.json...`` rewrites ``DURATIONS`` from the
records that ``CI_SHARD_DURATIONS_OUT`` makes. It needs only the standard library, so the CI
job every integration shard waits for installs nothing.
"""

import json
import os
import sys
from collections import defaultdict
from pathlib import Path

DURATIONS = Path(__file__).with_name(
    os.getenv("CI_SHARD_DURATIONS_FILE", "integration-durations.json")
)


# The short keys keep DURATIONS under the repository's file-size cap.
def _key(path):
    return path.removeprefix("tests/").removesuffix(".py")


def recorded():
    return {
        f"tests/{key}.py": seconds for key, seconds in json.loads(DURATIONS.read_text()).items()
    }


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
    if not sys.argv[1:]:
        sys.exit("usage: python3 -m tests.ci_shard_weights SHARD_RECORD.json...")
    merge(sys.argv[1:])
