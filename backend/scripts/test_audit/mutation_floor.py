"""Require a minimum share of generated mutants to be killed by pytest."""

import json
import sys
from pathlib import Path


def main() -> None:
    """Report the measured score and fail on incomplete results or a missed floor."""
    floor = int(sys.argv[1])
    stats = json.loads(Path("mutants/mutmut-cicd-stats.json").read_text())
    killed, total = stats["killed"], stats["total"]
    if total <= 0 or total != killed + stats["survived"] + stats["no_tests"] + stats["timeout"]:
        sys.exit("Mutation run produced no mutants or incomplete results")

    print(f"Mutation score {killed}/{total} ({killed / total:.2%}), floor {floor}%", flush=True)
    if 100 * killed < floor * total:
        sys.exit("Mutation score is below the floor")


if __name__ == "__main__":
    main()
