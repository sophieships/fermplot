"""A claim inside a kind's claim window hides its waiting jobs; one just outside does not."""

from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db import stuck_states
from tests.artifact_fixtures import (
    series_study as series_study,
)
from tests.response_fixtures import _queued_jobs, claim_response
from tests.response_fixtures import responses as responses

pytestmark = pytest.mark.integration

MARGIN = timedelta(minutes=1)


def test_the_claim_window_decides_whether_a_waiting_job_is_listed(
    responses, guarded_database, backdate_row
):
    client, engine, _actor, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=2)
    claimed = claim_response(engine).job_id
    with Session(engine) as db:
        waiting = db.scalar(text("SELECT id FROM jobs WHERE state = 'queued'"))
    window = stuck_states.CLAIM_DEADLINE
    backdate_row("jobs", waiting, window + timedelta(hours=1), "run_after")

    def listed():
        report: dict[str, Any] = stuck_states.stuck_states(guarded_database.database_url)
        return {row["job_id"]: row["stuck"] for row in report["rows"] if row["machine"] == "job"}

    backdate_row("jobs", claimed, window - MARGIN, "claimed_at")
    assert listed() == {}
    backdate_row("jobs", claimed, 2 * MARGIN, "claimed_at")
    assert listed() == {str(waiting): "owner_absent"}
