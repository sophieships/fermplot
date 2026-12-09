"""A response's analysis scale is declared when it is created and never changes."""

import pytest
from sqlalchemy import text

from tests.migration_fixtures import _refused
from tests.response_fixtures import (
    _etag,
    _experiment_with_runs,
    _put_responses,
    _spec,
    _versions,
)
from tests.response_fixtures import (
    responses as responses,
)

pytestmark = pytest.mark.integration


def test_the_scale_is_declared_at_creation_and_a_change_is_refused(responses):
    client, engine, _, catalogue = responses
    experiment_id, _, _ = _experiment_with_runs(client, engine, runs=1)
    created = _put_responses(
        client,
        experiment_id,
        {
            "responses": [
                {
                    "label": "Titer",
                    "position": 1,
                    "is_primary": True,
                    "spec": _spec(catalogue),
                    "analysis_scale": "log",
                },
                {"label": "Acetate", "position": 2, "spec": _spec(catalogue)},
            ]
        },
    )
    assert created.status_code == 200, created.text
    listed = _versions(client, experiment_id)
    assert {label: row["analysis_scale"] for label, row in listed.items()} == {
        "Titer": "log",
        "Acetate": "raw",
    }
    etag = _etag(client, experiment_id)

    changed = _put_responses(
        client,
        experiment_id,
        {
            "responses": [
                {"id": listed["Acetate"]["id"], "label": "Peak acetate", "analysis_scale": "log"},
            ]
        },
    )

    assert changed.status_code == 422, changed.text
    assert changed.json()["detail"] == {
        "code": "design_validation_failed",
        "errors": [{"pointer": "/responses/0/analysis_scale", "code": "response_scale_immutable"}],
        "error_total": 1,
    }
    assert _versions(client, experiment_id) == listed
    assert _etag(client, experiment_id) == etag
    restated = _put_responses(
        client,
        experiment_id,
        {
            "responses": [
                {"id": listed["Titer"]["id"], "label": "Peak titer", "analysis_scale": "log"},
            ]
        },
    )
    assert restated.status_code == 200, restated.text
    assert _versions(client, experiment_id)["Peak titer"]["analysis_scale"] == "log"


def test_the_database_refuses_an_unknown_analysis_scale(responses):
    _, engine, _, _ = responses
    with engine.begin() as connection:
        experiment = connection.scalar(
            text("""
            INSERT INTO experiments (workspace_id, name)
            SELECT id, 'Scale guard' FROM workspaces ORDER BY slug LIMIT 1 RETURNING id
        """)
        )
    statement = """
        INSERT INTO experiment_response_definitions
            (workspace_id, experiment_id, label, position, objective, is_primary, analysis_scale)
        SELECT workspace_id, id, :label, :position, 'descriptive', :position = 1, :scale FROM experiments WHERE id = :experiment
    """
    with engine.begin() as connection:
        default = connection.scalar(
            text("""
                INSERT INTO experiment_response_definitions
                    (workspace_id, experiment_id, label, position, objective)
                SELECT workspace_id, id, 'Default', 2, 'descriptive'
                FROM experiments WHERE id = :experiment
                RETURNING analysis_scale
            """),
            {"experiment": experiment},
        )
        assert default == "raw"
        connection.execute(
            text(statement),
            {"experiment": experiment, "scale": "log", "label": "Titer", "position": 1},
        )
    assert _refused(
        engine,
        statement,
        {"experiment": experiment, "scale": "sqrt", "label": "Invalid", "position": 3},
    ) == (
        "23514",
        "chk_experiment_response_definitions_analysis_scale",
    )
