"""Fail unless every integration shard recorded the same collection and file assignment."""

import json
import sys
from pathlib import Path


def main(root: Path, count: int) -> str:
    """Return a confirmation, or exit with the reason the shard records disagree."""
    expected = {f"integration-split-{index}" for index in range(1, count + 1)}
    names = {path.name for path in root.iterdir()} if root.is_dir() else set()
    if names != expected:
        found = ", ".join(sorted(names)) or "none"
        sys.exit(f"Expected {count} integration splits, found: {found}")
    records = {name: (root / name / f"{name}.json").read_bytes() for name in sorted(names)}
    if len(set(records.values())) != 1:
        for name, record in records.items():
            print(name, record.decode().strip())
        sys.exit("Integration shards disagree on the test collection or file assignment.")
    record = json.loads(next(iter(records.values())))
    if record["shard_count"] != count:
        sys.exit(f"Expected a split for {count} shards, got {record['shard_count']}.")
    return f"All {count} shards agree on the split of {record['test_count']} tests."


if __name__ == "__main__":
    print(main(Path(sys.argv[1]), int(sys.argv[2])))
