"""Command line: ``python -m scripts.test_audit report ...`` from ``backend/``."""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from scripts.test_audit import matrix, report, signals


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m scripts.test_audit")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("report", help="per-line test lists and functions no test ran")
    run.add_argument("--coverage", type=Path, required=True, help="coverage.py data file")
    run.add_argument("--junit", type=Path, action="append", required=True)
    run.add_argument("--out", type=Path, required=True)
    run.add_argument(
        "--source-root",
        type=Path,
        default=Path(),
        help="backend directory the coverage was recorded in (default: current directory)",
    )
    return parser


def run_report(arguments: argparse.Namespace) -> dict[str, object]:
    """Build every output in ``arguments.out`` and return the report document."""
    started = time.perf_counter()
    root = arguments.source_root
    suite = matrix.backend_suite(arguments.coverage, arguments.junit, root)
    unexecuted = signals.unexecuted_functions(root, suite.executed)
    out: Path = arguments.out
    out.mkdir(parents=True, exist_ok=True)
    report.write_line_tests(out / "line-tests.json", suite)
    document = report.shorten_strings(
        {
            "inputs": {
                "coverage": str(arguments.coverage),
                "junit": [str(path) for path in arguments.junit],
                "source_root": str(root),
            },
            **report.suite_document(suite, unexecuted),
            "wall_seconds": round(time.perf_counter() - started, 2),
        }
    )
    report.write_json(out / "report.json", document)
    (out / "report.md").write_text(report.markdown(document))
    return document


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line and return the exit status."""
    arguments = _parser().parse_args(argv)
    document = run_report(arguments)
    print(f"wrote {arguments.out} in {document['wall_seconds']:.1f} s", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
