"""API coverage for saving an event-aligned Compare view."""

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.domain import RunEvent
from tests.artifact_fixtures import ORIGIN, _create, _created_artifact, _detail, _timeseries_spec
from tests.artifact_fixtures import artifact_study as artifact_study
from tests.artifact_fixtures import series_study as series_study
from tests.migration_fixtures import migrated_engine as migrated_engine

pytestmark = pytest.mark.integration


def test_compare_capture_freezes_each_anchor_and_refuses_changed_inputs(artifact_study):
    study = artifact_study
    anchored, untimed = study.run_ids
    first_id, untimed_id = uuid4(), uuid4()
    with Session(study.engine) as db:
        db.add_all(
            [
                RunEvent(
                    id=first_id,
                    run_id=anchored,
                    event_type="temperature_shift",
                    event_ts_utc=ORIGIN + timedelta(hours=1),
                ),
                RunEvent(id=untimed_id, run_id=untimed, event_type="temperature_shift"),
            ]
        )
        db.commit()

    compare = study.client.post(
        "/api/runs/compare",
        json={
            "series_representation": "acquisition-v1",
            "run_ids": list(map(str, study.run_ids)),
            "event_anchor": "temperature_shift",
        },
    )
    assert compare.status_code == 200, compare.text
    displayed = compare.json()
    spec = _timeseries_spec(study, event_anchor="temperature_shift")
    spec["compare_capture"] = {
        key: displayed[key] for key in ("input_revisions", "catalog_fingerprint", "event_alignment")
    }
    artifact_id = _created_artifact(study, spec)
    payload = _detail(study, artifact_id)["head_materialization"]["payload"]
    assert payload["compare_capture"]["event_alignment"]["anchors"] == [
        {
            "run_id": str(anchored),
            "event_type": "temperature_shift",
            "status": "found",
            "event_id": str(first_id),
            "event_ts_utc": "2026-01-01T01:00:00Z",
        },
        {
            "run_id": str(untimed),
            "event_type": "temperature_shift",
            "status": "missing_timestamp",
            "event_id": str(untimed_id),
            "event_ts_utc": None,
        },
    ]
    assert [entry["times"] for entry in payload["series"]] == [[-1.0, 0.0, 1.0]]

    with Session(study.engine) as db:
        db.add(RunEvent(run_id=untimed, event_type="temperature_shift", event_ts_utc=ORIGIN))
        db.commit()

    stale = _create(study, spec)
    assert stale.status_code == 409, stale.text
    assert stale.json()["detail"]["code"] == "compare_capture_inputs_changed"
