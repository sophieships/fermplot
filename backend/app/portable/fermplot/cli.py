"""Check or send instrument exports, inspect a study, or validate a review draft."""

import argparse
import json
import sys
from importlib.util import find_spec
from pathlib import Path

from . import watch
from .draft import Draft
from .study import Study
from .workspace_bundle import verify_workspace_bundle


def _check(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    if sys.version_info < (3, 12) or find_spec("python_calamine") is None:
        parser.error("fp check requires Python 3.12 or later and the fermplot[check] extra")

    bundled = Path(__file__).with_name("_readers")
    if bundled.is_dir():
        roots = [bundled, bundled / "layout_skeleton"]
    else:
        backend = Path(__file__).resolve().parents[3]
        roots = [backend, backend.parent / "scripts/layout_skeleton"]
    sys.path[:0] = map(str, roots)
    try:
        from .check import run

        if not run(args.path, args.json, args.skeleton):
            raise SystemExit(1)
    except Exception as error:  # noqa: BLE001 - reader tracebacks can contain private cell values.
        parser.exit(2, f"fp check failed ({type(error).__name__})\n")
    finally:
        del sys.path[: len(roots)]


def main() -> None:
    parser = argparse.ArgumentParser(prog="fp", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    watch.arguments(commands.add_parser("watch", help="Send new exports to the inbox"))
    check = commands.add_parser("check", help="Read an instrument export locally")
    check.add_argument("path", type=Path, help="CSV, TSV, TXT or XLSX export")
    check.add_argument("--json", action="store_true", help="Print a JSON report")
    check.add_argument("--skeleton", type=Path, metavar="OUT", help="Write a scrubbed copy")
    commands.add_parser("inspect", help="List responses and run evidence").add_argument(
        "matrix", type=Path
    )
    commands.add_parser("validate", help="Check a draft before review").add_argument(
        "draft", type=Path
    )
    verify = commands.add_parser("verify-bundle", help="Verify a workspace export bundle offline")
    verify.add_argument("path", type=Path, help="Workspace export ZIP bundle")
    verify.add_argument("--json", action="store_true", help="Print a JSON report")
    args = parser.parse_args()
    if args.command == "watch":
        watch.run(args)
        return
    if args.command == "check":
        _check(parser, args)
        return
    if args.command == "verify-bundle":
        report = verify_workspace_bundle(args.path)
        if args.json:
            json.dump(report.model_dump(mode="json"), sys.stdout, indent=2)
            print()
        elif report.ok:
            print(
                f"OK: {report.workspace_name} ({report.workspace_id}) — "
                f"{report.verified_members} members verified ({report.total_bytes} bytes)."
            )
        else:
            print(f"FAILED: {len(report.errors)} verification error(s):")
            for err in report.errors:
                print(f"  - {err}")
        if not report.ok:
            raise SystemExit(1)
        return
    try:
        if args.command == "validate":
            draft = Draft.read(args.draft)
            print(f"Valid draft for {draft.selection.response_id}. Results → Open analysis draft.")
            return
        study = Study.read(args.matrix)
        matrix = study.matrix
        responses = []
        for response in matrix.responses:
            rows = study.observations(response.id)
            responses.append(
                {
                    **response.model_dump(mode="json"),
                    "eligible_runs": sum(row.exclusion is None for row in rows),
                    "observations": [row.model_dump(mode="json") for row in rows],
                }
            )
        json.dump(
            {
                "source": study.source.model_dump(mode="json"),
                "selection": matrix.selection.model_dump(mode="json"),
                "factor_columns": [col.model_dump(mode="json") for col in matrix.factor_columns],
                "catalogue_epoch": matrix.catalogue_epoch,
                "active_plan_id": str(matrix.active_plan_id) if matrix.active_plan_id else None,
                "active_plan_digest": matrix.active_plan_digest,
                "scale": "Check Effects during review",
                "responses": responses,
            },
            sys.stdout,
            indent=2,
        )
        print()
    except (OSError, ValueError) as error:
        parser.error(str(error))
