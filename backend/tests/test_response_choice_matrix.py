"""Keep the full matrix choice marker projection within the prepared payload limit."""

from tests.test_response_foundation import _table_study


def test_a_full_matrix_of_choice_markers_fits_the_prepared_budget():
    from uuid import UUID

    from app.schemas.prepared_study import PreparedCell
    from app.services.prepared_study import project_matrix

    study = _table_study(512)
    template = study.responses[0]
    responses = [template.model_copy(update={"id": UUID(int=3000 + index)}) for index in range(12)]
    keys = ["response_acquisition", "response_qualities", "response_window"]
    cells = [
        PreparedCell(response_id=response.id, freshness="current", non_default_choices=keys)
        for response in responses
    ]
    rows = [row.model_copy(update={"cells": cells}) for row in study.rows]
    result = project_matrix(study.model_copy(update={"rows": rows, "responses": responses}))
    assert sum(len(row.cells) for row in result.rows) == 6_144
    assert result.rows[-1].cells[-1].model_dump(mode="json")["non_default_choices"] == keys
