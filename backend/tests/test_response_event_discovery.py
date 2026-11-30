"""Event discovery finds an event type the way a spec event window resolves it."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.domain import RunEvent
from tests.response_fixtures import _experiment_with_runs
from tests.response_fixtures import responses as responses

pytestmark = pytest.mark.integration


def test_discovering_an_event_type_ignores_its_case_and_padding(responses):
    client, engine, _, _ = responses
    experiment_id, (run_id,), _ = _experiment_with_runs(client, engine, runs=1)
    with Session(engine) as db:
        events = [
            RunEvent(
                id=uuid4(),
                run_id=run_id,
                event_type=event_type,
                time_source="manual",
                event_ts_utc=datetime(2026, 5, 1, hour, tzinfo=timezone.utc),
            )
            for event_type, hour in (("Inoculation", 3), (" feed\t", 5), ("induction", 7))
        ]
        db.add_all(events)
        db.commit()
        inoculation_id, feed_id, _ = (str(row.id) for row in events)
    path = f"/api/experiments/{experiment_id}/response-input-runs/{run_id}/events"

    for asked, expected_id in (("inoculation", inoculation_id), ("FEED", feed_id)):
        found = client.get(path, params={"event_type": asked})
        assert found.status_code == 200, found.text
        assert [row["id"] for row in found.json()["events"]] == [expected_id]
