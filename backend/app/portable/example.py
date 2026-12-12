"""Use the same calls in a script, Jupyter or a marimo cell."""

import sys

from fermplot.study import Study


def compare(matrix: str, response_id: str, destination: str) -> None:
    study = Study.read(matrix)
    for row in study.observations(response_id):
        unit = row.unit
        print(
            row.run_name,
            row.value if row.exclusion is None else row.exclusion,
            row.value_unit,
            unit.replicate_kind if unit else None,
            unit.replicate_group if unit else None,
        )

    draft = study.compare(
        response_id,
        question="Does counting independent units change the treatment ranking?",
        narrative=[
            "Compare the per-run means with the fitted estimates and their intervals.",
            "Check the replicate declarations before interpreting the order.",
        ],
    )
    draft.write(destination)


if __name__ == "__main__":
    compare(*sys.argv[1:])
