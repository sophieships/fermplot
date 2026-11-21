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
    run = commands.add_parser("report", help="coverage matrix, set cover, clusters and signals")
    run.add_argument("--coverage", type=Path, required=True, help="coverage.py data file")
    run.add_argument("--junit", type=Path, action="append", required=True)
    run.add_argument(
        "--core-tests", type=Path, required=True, help="output of pytest --collect-only -q -m core"
    )
    run.add_argument("--frontend", type=Path, action="append", default=[], help="frontend JSONL")
    run.add_argument("--out", type=Path, required=True)
    run.add_argument("--similarity", type=float, default=0.9)
    run.add_argument(
        "--source-root",
        type=Path,
        default=Path(),
        help="backend directory the coverage was recorded in (default: current directory)",
    )
    return parser


def run_report(arguments: argparse.Namespace) -> dict:
    """Build every output in ``arguments.out`` and return the report document."""
    started = time.perf_counter()
    timings: dict[str, float] = {}

    def lap(name: str, since: float) -> float:
        now = time.perf_counter()
        timings[name] = round(now - since, 2)
        return now

    root = arguments.source_root
    backend = matrix.backend_suite(
        arguments.coverage, arguments.junit, matrix.read_core(arguments.core_tests), root
    )
    mark = lap("load_backend", started)
    suites = {"backend": report.analyse_suite(backend, arguments.similarity)}
    mark = lap("analyse_backend", mark)
    records = matrix.read_frontend(arguments.frontend) if arguments.frontend else None
    if records is not None:
        suites["frontend"] = report.analyse_suite(
            matrix.frontend_suite(records), arguments.similarity
        )
        mark = lap("frontend", mark)
    static = report.static_document(
        signals.static_test_signals(root),
        signals.frontend_without_assertions(records) if records is not None else None,
    )
    mark = lap("static_signals", mark)
    production = report.production_document(
        signals.unexecuted_functions(root, backend.executed), signals.duplicate_functions(root)
    )
    mark = lap("production_signals", mark)

    out: Path = arguments.out
    out.mkdir(parents=True, exist_ok=True)
    report.write_line_tests(out / "line-tests.json", backend)
    report.write_json(out / "candidates.json", report.candidates_document(suites))
    mark = lap("write_matrix_outputs", mark)
    document = report.shorten_strings(
        {
            "inputs": {
                "coverage": str(arguments.coverage),
                "junit": [str(path) for path in arguments.junit],
                "core_tests": str(arguments.core_tests) if arguments.core_tests else None,
                "frontend": [str(path) for path in arguments.frontend],
                "source_root": str(root),
            },
            "wall_seconds": round(time.perf_counter() - started, 2),
            "timings": timings,
            "suites": suites,
            "static": static,
            "production": production,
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
