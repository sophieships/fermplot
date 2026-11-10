"""An event window finds its event the way the comparison anchor does."""

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.domain import Run, RunEvent
from app.schemas.scientific_specs import ScientificSpecV1
from tests.retained_execution_fixtures import prepare
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture


@pytest.mark.integration
@pytest.mark.parametrize("scalar_fixture", [10.0], indirect=True)
@pytest.mark.parametrize(
    ("stored_types", "expected_kind", "expected_reason"),
    [
        (["Inoculation"], "event", None),
        ([" INOCULATION "], "event", None),
        (["\tInoculation\t"], "event", None),
        (["inoculation\n"], "event", None),
        (["Inoculation", "inoculation"], "unresolved", "event_repeated"),
        (["induction"], "unresolved", "event_missing"),
    ],
)
def test_an_event_window_matches_the_event_type_trimmed_and_lower_cased(
    scalar_fixture, stored_types, expected_kind, expected_reason
):
    fixture = scalar_fixture
    with Session(fixture.engine) as db:
        origin = db.get(Run, fixture.run_id).origin_ts_utc
        event_ids = [uuid4() for _ in stored_types]
        db.add_all(
            RunEvent(
                id=event_id,
                run_id=fixture.run_id,
                event_type=event_type,
                event_ts_utc=origin + timedelta(hours=11),
            )
            for event_id, event_type in zip(event_ids, stored_types, strict=True)
        )
        db.commit()
    payload = fixture.spec.model_dump(mode="json")
    payload["selection"]["window"] = {
        "kind": "event",
        "event": {"policy": "unique_event_type:v1", "event_type": "inoculation"},
    }
    payload["calculation"] = {"method": "event_value:v1", "parameters": {"selection": "exact"}}
    fixture.spec = ScientificSpecV1.model_validate(payload)

    prepared, _ = prepare(fixture)

    recorded = prepared.context.window
    assert (recorded.kind, recorded.reason) == (expected_kind, expected_reason)
    if expected_kind == "event":
        assert (recorded.instance_id, recorded.event_hours) == (event_ids[0], 11.0)
        assert prepared.context.result.value == 3
