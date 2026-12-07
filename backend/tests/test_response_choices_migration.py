"""Replay the response choice migration with an authored specification."""

import pytest

from tests.migration_fixtures import _alembic
from tests.response_fixtures import _put_responses, _spec, _titer_selection, _versions
from tests.response_fixtures import responses as responses

pytestmark = pytest.mark.integration

PREVIOUS = "withdrawal_kinds_20261206_01"


@pytest.mark.usefixtures("pre_balance_manifest_schema")
def test_response_spec_remains_readable_through_upgrade_downgrade_and_reupgrade(
    responses, guarded_database
):
    client, engine, _, catalogue = responses
    experiment, _, _ = _titer_selection(client, engine, catalogue, runs=1)

    def active():
        [definition] = _versions(client, experiment).values()
        return definition["id"], definition["active_spec"]

    def migrate(operation, revision):
        replay = _alembic(guarded_database, operation, revision)
        assert replay.returncode == 0, replay.stderr

    response_id, original = active()
    assert original["choices"]
    migrate("downgrade", PREVIOUS)
    migrate("upgrade", "head")
    _, legacy = active()
    assert legacy == {key: value for key, value in original.items() if key != "choices"}

    edited = _put_responses(
        client,
        experiment,
        {"responses": [{"id": response_id, "spec": _spec(catalogue, "last:v1")}]},
    )
    assert edited.status_code == 200, edited.text
    _, changed = active()
    method = next(choice for choice in changed["choices"] if choice["key"] == "response_method")
    assert method["value"] == "last:v1" and method["origin"]["kind"] == "person"
    migrate("downgrade", PREVIOUS)
    migrate("upgrade", "head")
    assert active()[1] == {key: value for key, value in changed.items() if key != "choices"}
    checked = _alembic(guarded_database, "check")
    assert checked.returncode == 0, checked.stdout + checked.stderr
