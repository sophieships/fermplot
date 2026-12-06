"""Write a skeleton of an export: the same layout with every value replaced."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from skeleton_reading import SkeletonRefused
from skeleton_rewrite import Report, skeletonize

WORKBOOK_SUFFIX = ".xlsx"
NEEDS_BACKEND = (
    "reading a workbook needs fermPlot's backend environment ({error}); from a checkout, "
    "run: cd backend && PYTHONPATH=. uv run python ../scripts/layout_skeleton EXPORT.xlsx"
)


def shown(text: str) -> str:
    """Return kept text as printed: quoted with escapes when a terminal would act on it."""
    return text if text.isprintable() else repr(text)


def print_report(output: Path, report: Report) -> None:
    """Print where the skeleton went and every piece of text it kept."""
    print(f"Wrote {output}")
    if not report.kept:
        print("No text was kept; every value was replaced.")
        return
    print("Kept text (read this before sharing the skeleton):")
    for role in (
        "sheet",
        "preamble key",
        "group label",
        "header",
        "units",
        "status word",
        "number format",
        "UTC offset",
        "date part",
        "time of day",
        "seconds",
        "fraction",
        "unchanged cell",
    ):
        texts = dict.fromkeys(text for kept_role, text in report.kept if kept_role == role)
        items = [shown(text) for text in texts]
        if items:
            print(f"  {role}: " + " | ".join(items))
    print("Every other value was replaced.")


def workbook_skeleton(source: Path, **options: object) -> tuple[bytes, Report]:
    """Return the skeleton of one worksheet and the text it kept.

    Raises:
        SkeletonRefused: When the backend cannot be imported or the sheet is refused.
    """
    try:
        # Imported here: a delimited export needs the standard library alone.
        from skeleton_workbook import read_workbook, skeletonize_workbook
    except ImportError as error:
        raise SkeletonRefused(NEEDS_BACKEND.format(error=error)) from error
    skeleton = skeletonize_workbook(read_workbook(source), **options)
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
    parser.add_argument(
        "--keep",
        action="append",
        default=[],
        metavar="TOKEN",
        help="keep TOKEN verbatim wherever it appears in a value cell (repeatable)",
    )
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
                source,
                sheet=args.sheet,
                rows=args.rows,
                mask_headers=args.mask_headers,
                seed=args.seed,
                keep_tokens=args.keep,
            )
        else:
            skeleton = skeletonize(
                source.read_bytes(),
                mask_headers=args.mask_headers,
                seed=args.seed,
                keep_tokens=args.keep,
            )
            data, report = skeleton.data, skeleton.report
    except SkeletonRefused as error:
        print(f"nothing written: {error}", file=sys.stderr)
        return 2
    output.write_bytes(data)
    print_report(output, report)
    return 0
