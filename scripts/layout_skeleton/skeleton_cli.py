"""Write a skeleton of a delimited export: the same layout with every value replaced."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from skeleton_reading import SkeletonRefused
from skeleton_rewrite import Report, skeletonize


def print_report(output: Path, report: Report) -> None:
    """Print where the skeleton went and every piece of text it kept."""
    print(f"Wrote {output}")
    if not report.kept:
        print("No text was kept; every value was replaced.")
        return
    print("Kept text (read this before sharing the skeleton):")
    for role in (
        "preamble key",
        "header",
        "units",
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


def main(argv: Sequence[str] | None = None) -> int:
    """Write the skeleton of one export and print the text it kept."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("input", type=Path, help="delimited text export (CSV, TSV, TXT)")
    parser.add_argument(
        "-o", "--output", type=Path, help="where to write (default: NAME.skeleton.EXT)"
    )
    parser.add_argument("--mask-headers", action="store_true", help="replace header cells too")
    parser.add_argument("--seed", type=int, help="seed for reproducible output")
    args = parser.parse_args(argv)

    source = args.input
    output = args.output or source.with_name(f"{source.stem}.skeleton{source.suffix}")
    if not source.is_file():
        print(f"not a file: {source}", file=sys.stderr)
        return 2
    if output.resolve() == source.resolve():
        print("refusing to overwrite the input; pass another -o PATH", file=sys.stderr)
        return 2
    try:
        skeleton = skeletonize(source.read_bytes(), mask_headers=args.mask_headers, seed=args.seed)
    except SkeletonRefused as error:
        print(f"nothing written: {error}", file=sys.stderr)
        return 2
    output.write_bytes(skeleton.data)
    print_report(output, skeleton.report)
    return 0
