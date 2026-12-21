"""Inspect a local matrix or validate a review draft without a connection."""

import argparse
import json
import sys
from pathlib import Path

from .draft import Draft
from .study import Study


def main() -> None:
    parser = argparse.ArgumentParser(prog="fp", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("inspect", help="List responses and run evidence").add_argument(
        "matrix", type=Path
    )
    commands.add_parser("validate", help="Check a draft before review").add_argument(
        "draft", type=Path
    )
    args = parser.parse_args()
    try:
        if args.command == "validate":
            draft = Draft.read(args.draft)
            print(
                f"Valid draft for {draft.selection.response_id}. Preview both requests in fermPlot."
            )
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
                "scale": "Resolve at Effects preview",
                "responses": responses,
            },
            sys.stdout,
            indent=2,
        )
        print()
    except (OSError, ValueError) as error:
        parser.error(str(error))
