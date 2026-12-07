"""Migration replay and compatibility with a prepared v2 completion."""

import pytest

from tests.analysis_plan_fixtures import study as study
from tests.migration_fixtures import _alembic
from tests.planning_fixtures import use_v2_completions_for_historical_fixture
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_effects_captures_api import _complete, _completion

pytestmark = pytest.mark.integration


@pytest.mark.usefixtures("pre_balance_manifest_schema")
def test_effects_capture_migration_round_trip_preserves_a_v2_completion(study, guarded_database):
    upgraded = _alembic(guarded_database, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr
    study.refresh(study.run_ids)
    milestone = _complete(study, acknowledge_incomplete=True, reason="Reference has no result")
    assert milestone["effects_captures"]
    refused = _alembic(guarded_database, "downgrade", "equivalence_targets_20261206")
    assert refused.returncode != 0
    assert _completion(study) == milestone
    use_v2_completions_for_historical_fixture(guarded_database)
    for action, revision in (
        ("downgrade", "equivalence_targets_20261206"),
        ("upgrade", "head"),
        ("downgrade", "equivalence_targets_20261206"),
        ("upgrade", "head"),
    ):
        answer = _alembic(guarded_database, action, revision)
        assert answer.returncode == 0, answer.stderr
    historical = _completion(study)
    assert historical["conclusion"] == "Retained Effects"
    assert historical["response_manifest"]["matrix"] == milestone["response_manifest"]["matrix"]
    assert historical["scalar_pins"] == milestone["scalar_pins"]
    assert historical["effects_captures"] == []
