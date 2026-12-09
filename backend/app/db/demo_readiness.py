"""Expected study coverage and board evidence for the demo smoke check."""


def demo_expectations() -> tuple[str, dict[str, tuple[int, list[str]]], dict[str, tuple[str, int]]]:
    """Return the featured board and the response counts the demo should expose."""
    from app.db.corpus.studies import StudyProductivityResponse
    from app.db.demo_board_plan import lead_board_title, select_board_studies
    from scripts.synth_data.studies.definitions import CHO_CAMPAIGN, STUDIES

    executed = [(study, study.executed_units()) for study in STUDIES if study.responses]
    lead, review, comparison = select_board_studies(
        [
            {
                "name": study.name,
                "run_ids": [study.run_key(unit) for unit in units],
                "treatments": len({tuple(sorted(unit.planned.items())) for unit in units}),
                "blocked": any(unit.block_label is not None for unit in units),
            }
            for study, units in executed
            if units
        ]
    )
    full_studies = {lead["name"], review["name"], CHO_CAMPAIGN.name}
    comparison_name = comparison["name"] if comparison is not None else None
    return (
        lead_board_title(lead["name"]),
        {
            study.name: (
                sum(unit.sample_role in {"treatment", "control"} for unit in units),
                [
                    r.label
                    for r in study.responses
                    if not isinstance(r, StudyProductivityResponse)
                    and (study.name in full_studies or r.is_primary)
                ],
            )
            for study, units in executed
            if study.name in full_studies or study.name == comparison_name
        },
        {
            study.name: (response.label, len(units))
            for study, units in executed
            for response in study.responses
            if isinstance(response, StudyProductivityResponse)
        },
    )
