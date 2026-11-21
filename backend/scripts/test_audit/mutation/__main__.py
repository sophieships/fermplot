"""Command line: ``python -m scripts.test_audit.mutation plan|analyze pseudo|ablation``."""

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from scripts.test_audit.mutation import analyze, plan


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command named in ``argv`` and return the exit status."""
    parser = _parser()
    args = parser.parse_args(argv)
    if args.mode == "ablation" and args.candidates is None:
        parser.error("ablation needs --candidates")
    if args.command == "plan":
        return _plan(args)
    return _analyze(args)


def _plan(args: argparse.Namespace) -> int:
    line_tests = plan.load_line_tests(args.line_tests, args.paths)
    survivors = analyze.load_results(args.survivors) if args.survivors else None
    if args.mode == "pseudo":
        built = plan.pseudo_plan(
            line_tests, args.root, first=args.first, survivors=survivors, cap=args.cap or 200
        )
    else:
        candidates = json.loads(args.candidates.read_text(encoding="utf-8"))
        built = plan.ablation_plan(
            line_tests,
            candidates,
            args.root,
            keep_sample=args.keep_sample,
            per_line=args.per_line,
            survivors=survivors,
            cap=args.cap or 100,
        )
    built.timeout = {"factor": args.timeout_factor, "floor": args.timeout_floor}
    for path in plan.write_plan(built, args.out, args.shards):
        written = json.loads(path.read_text(encoding="utf-8"))
        runs = sum(len(run["mutants"]) for run in written["runs"])
        seconds = sum(run["duration"] * (len(run["mutants"]) + 1) for run in written["runs"])
        print(
            f"{path}: {len(written['mutants'])} mutants, {len(written['runs'])} tests, "
            f"{runs} mutant runs, about {seconds:.0f} s of test time"
        )
    for file in built.unreadable:
        print(f"skipped unreadable source {file}", file=sys.stderr)
    return 0


def _analyze(args: argparse.Namespace) -> int:
    mutants = analyze.load_mutants(args.mutants)
    results = analyze.load_results(args.results)
    if args.mode == "pseudo":
        report = analyze.pseudo_report(mutants, results)
        markdown = analyze.pseudo_markdown(report)
    else:
        candidates = json.loads(args.candidates.read_text(encoding="utf-8"))
        durations = plan.load_line_tests(args.line_tests, ()).durations if args.line_tests else {}
        report = analyze.ablation_report(
            mutants, results, candidates["remove"], candidates["keep"], durations
        )
        markdown = analyze.ablation_markdown(report)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=1)
    markdown_path = args.markdown or args.out.with_suffix(".md")
    markdown_path.write_text(markdown, encoding="utf-8")
    print(f"wrote {args.out} and {markdown_path}")
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m scripts.test_audit.mutation")
    commands = parser.add_subparsers(dest="command", required=True)

    plan_parser = commands.add_parser("plan", help="write a mutation plan")
    plan_parser.add_argument("mode", choices=("pseudo", "ablation"))
    plan_parser.add_argument("--line-tests", type=Path, required=True)
    plan_parser.add_argument("--candidates", type=Path)
    plan_parser.add_argument("--paths", nargs="+", default=["app"])
    plan_parser.add_argument("--root", type=Path, default=Path())
    plan_parser.add_argument("--first", type=int, default=5)
    plan_parser.add_argument("--keep-sample", type=int, default=5)
    plan_parser.add_argument("--per-line", type=int, default=2)
    plan_parser.add_argument("--survivors", type=Path, nargs="+")
    plan_parser.add_argument("--cap", type=int, help="round-two tests per mutant (200 or 100)")
    plan_parser.add_argument("--shards", type=int, default=1)
    plan_parser.add_argument("--timeout-factor", type=float, default=10.0)
    plan_parser.add_argument("--timeout-floor", type=float, default=10.0)
    plan_parser.add_argument("--out", type=Path, required=True)

    analyze_parser = commands.add_parser("analyze", help="summarise mutation results")
    analyze_parser.add_argument("mode", choices=("pseudo", "ablation"))
    analyze_parser.add_argument("--mutants", type=Path, nargs="+", required=True)
    analyze_parser.add_argument("--results", type=Path, nargs="+", required=True)
    analyze_parser.add_argument("--candidates", type=Path)
    analyze_parser.add_argument("--line-tests", type=Path)
    analyze_parser.add_argument("--out", type=Path, required=True)
    analyze_parser.add_argument("--markdown", type=Path)
    return parser


if __name__ == "__main__":
    sys.exit(main())
