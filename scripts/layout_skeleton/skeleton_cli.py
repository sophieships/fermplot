"""Write a skeleton of an export: the same layout with every value replaced."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from skeleton_reading import SkeletonRefused
from skeleton_rewrite import Report, skeletonize

WORKBOOK_SUFFIX = ".xlsx"
BACKEND = Path(__file__).resolve().parent.parent.parent / "backend"
NEEDS_BACKEND = (
    "reading a workbook needs fermPlot's backend environment ({error}); from a checkout, "
    "run: cd backend && uv run python ../scripts/layout_skeleton EXPORT.xlsx"
)


def print_report(output: Path, report: Report) -> None:
    """Print where the skeleton went and every piece of text it kept."""
    print(f"Wrote {output}")
    if not report.kept:
        print("No text was kept; every value was replaced.")
        return
    print("Kept text (read this before sharing the skeleton):")
    for role in (
        "preamble key",
        "group label",
        "header",
        "units",
        "number format",
        "UTC offset",
        "date part",
        "time of day",
        "seconds",
        "fraction",
        "unchanged cell",
    ):
        items = list(dict.fromkeys(text for kept_role, text in report.kept if kept_role == role))
        if items:
            print(f"  {role}: " + " | ".join(items))
    print("Every other value was replaced.")


def workbook_skeleton(data: bytes, **options: object) -> tuple[bytes, Report]:
    """Return the skeleton of one worksheet and the text it kept.

    Raises:
        SkeletonRefused: When the backend cannot be imported or the sheet is refused.
    """
    if (BACKEND / "app").is_dir() and str(BACKEND) not in sys.path:
        # A checkout runs this from scripts/, and its environment does not install `app`.
        sys.path.append(str(BACKEND))
    try:
        # Imported here: a delimited export needs the standard library alone.
        from skeleton_workbook import skeletonize_workbook
    except ImportError as error:
        raise SkeletonRefused(NEEDS_BACKEND.format(error=error)) from error
    skeleton = skeletonize_workbook(data, **options)
    return skeleton.data, skeleton.report


def main(argv: Sequence[str] | None = None) -> int:
    """Write the skeleton of one export and print the text it kept."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "input", type=Path, help="delimited text export (CSV, TSV, TXT) or .xlsx workbook"
    )
    parser.add_argument(
        "-o", "--output", type=Path, help="where to write (default: NAME.skeleton.EXT)"
    )
    parser.add_argument("--mask-headers", action="store_true", help="replace header cells too")
    parser.add_argument("--seed", type=int, help="seed for reproducible output")
    parser.add_argument("--sheet", help="workbook only: the worksheet (default: its only one)")
    parser.add_argument(
        "--rows",
        type=int,
        help="workbook only: keep N table rows below the header; blank rows are kept",
    )
    args = parser.parse_args(argv)

    source = args.input
    output = args.output or source.with_name(f"{source.stem}.skeleton{source.suffix}")
    workbook = source.suffix.lower() == WORKBOOK_SUFFIX
    if not source.is_file():
        print(f"not a file: {source}", file=sys.stderr)
        return 2
    if output.resolve() == source.resolve():
        print("refusing to overwrite the input; pass another -o PATH", file=sys.stderr)
        return 2
    if not workbook and (args.sheet is not None or args.rows is not None):
        print(f"--sheet and --rows read a {WORKBOOK_SUFFIX} workbook", file=sys.stderr)
        return 2
    if args.rows is not None and args.rows < 1:
        print("--rows must be 1 or more", file=sys.stderr)
        return 2
    try:
        if workbook:
            data, report = workbook_skeleton(
                source.read_bytes(),
                sheet=args.sheet,
                rows=args.rows,
                mask_headers=args.mask_headers,
                seed=args.seed,
            )
        else:
            skeleton = skeletonize(
                source.read_bytes(), mask_headers=args.mask_headers, seed=args.seed
            )
            data, report = skeleton.data, skeleton.report
    except SkeletonRefused as error:
        print(f"nothing written: {error}", file=sys.stderr)
        return 2
    output.write_bytes(data)
    print_report(output, report)
    return 0
