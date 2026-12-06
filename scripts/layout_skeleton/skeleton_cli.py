"""Write skeletons of exports that share a clock and replacement labels."""

from __future__ import annotations

import argparse
import random
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from skeleton_reading import SkeletonRefused
from skeleton_rewrite import DelimitedExport, Report, plan
from skeleton_set import SetPlan

if TYPE_CHECKING:
    from skeleton_workbook import WorkbookExport

WORKBOOK_SUFFIX = ".xlsx"
NEEDS_BACKEND = (
    "reading a workbook needs fermPlot's backend environment ({error}); from a checkout, "
    "run: cd backend && PYTHONPATH=. uv run python ../scripts/layout_skeleton EXPORT.xlsx"
)


def shown(text: str) -> str:
    """Return kept text as printed: quoted with escapes when a terminal would act on it."""
    return text if text.isprintable() else repr(text)


def print_report(output: Path, report: Report, *others: tuple[Path, Report]) -> None:
    """Print each file's report, followed by the elapsed columns across the set."""
    reports = ((output, report), *others)
    for path, item in reports:
        _print_file_report(path, item)
    elapsed = [
        f"  {shown(str(path))}, column {column + 1}: {shown(name)}"
        for path, item in reports
        for column, name in item.elapsed.items()
    ]
    if elapsed:
        print("Elapsed columns:")
        print("\n".join(elapsed))


def _print_file_report(output: Path, report: Report) -> None:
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


def open_export(
    source: Path, sheet: str | None, rows: int | None
) -> DelimitedExport | WorkbookExport:
    """Read an export for planning, loading the workbook reader only for a workbook.

    Raises:
        SkeletonRefused: When the backend cannot be imported or the sheet is refused.
    """
    if source.suffix.lower() != WORKBOOK_SUFFIX:
        return DelimitedExport.read(source.read_bytes())
    try:
        from skeleton_workbook import WorkbookExport, read_workbook
    except ImportError as error:
        raise SkeletonRefused(NEEDS_BACKEND.format(error=error)) from error
    return WorkbookExport(read_workbook(source), sheet, rows)


def check_outputs(sources: Sequence[Path], outputs: Sequence[Path]) -> None:
    """Refuse destinations that would overwrite an input or another output."""
    inputs = {source.resolve() for source in sources}
    seen = set()
    for output in outputs:
        path = output.resolve()
        if path in inputs:
            raise SkeletonRefused(f"refusing to overwrite the input {output}")
        if path in seen:
            raise SkeletonRefused(f"more than one skeleton would be written to {output}")
        if output.is_dir():
            raise SkeletonRefused(f"the output path is a directory: {output}")
        seen.add(path)


def main(argv: Sequence[str] | None = None) -> int:
    """Write a set of skeletons after every export passes its safety checks."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "input",
        type=Path,
        nargs="+",
        metavar="FILE",
        help="delimited text exports (CSV, TSV, TXT) and .xlsx workbooks",
    )
    parser.add_argument(
        "--elapsed-column",
        action="append",
        default=[],
        metavar="NAME",
        help="shift plain numbers under this exact header on the shared elapsed clock (repeatable)",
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
    args = parser.parse_intermixed_args(argv)

    sources = args.input
    if args.output is not None and len(sources) > 1:
        print("-o requires exactly one input file", file=sys.stderr)
        return 2
    if (args.sheet is not None or args.rows is not None) and not any(
        source.suffix.lower() == WORKBOOK_SUFFIX for source in sources
    ):
        print(f"--sheet and --rows read a {WORKBOOK_SUFFIX} workbook", file=sys.stderr)
        return 2
    if args.rows is not None and args.rows < 1:
        print("--rows must be 1 or more", file=sys.stderr)
        return 2
    try:
        exports = []
        for source in sources:
            if not source.is_file():
                raise SkeletonRefused(f"not a file: {source}")
            try:
                exports.append(open_export(source, args.sheet, args.rows))
            except (SkeletonRefused, UnicodeError) as error:
                raise SkeletonRefused(f"{source}: {error}") from error

        shared = SetPlan(
            [export.table for export in exports],
            random.Random(args.seed),
            args.mask_headers,
            args.keep,
            args.elapsed_column,
        )
        rendered = []
        for index, export in enumerate(exports):
            try:
                planned, report = plan(export.table, shared)
                if isinstance(export, DelimitedExport):
                    skeleton = export.render(planned, report)
                else:
                    skeleton = export.render(
                        planned, report, shared.rng, shared.exclude, args.mask_headers
                    )
            except SkeletonRefused as error:
                raise SkeletonRefused(f"{sources[index]}: {error}") from error
            rendered.append(skeleton)
        outputs = (
            [args.output]
            if args.output is not None
            else [shared.output_path(source) for source in sources]
        )
        check_outputs(sources, outputs)
    except (OSError, SkeletonRefused) as error:
        print(f"nothing written: {error}", file=sys.stderr)
        return 2
    reports = []
    for index, skeleton in enumerate(rendered):
        output = outputs[index]
        output.write_bytes(skeleton.data)
        reports.append((output, skeleton.report))
    print_report(*reports[0], *reports[1:])
    return 0
