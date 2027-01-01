"""Series reads of a relative-frame source whose instants a declared origin projects."""

from __future__ import annotations

from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import literal, select, text

from app.db.database import SessionLocal
from app.models.domain import MeasurementChannel, MeasurementType, ProcessPhase, RunEvent
from tests.test_run_origin import (
    T0,
    _create_run,
    _declare_origin,
    _run_next_job,
    _upload,
)
from tests.unit_resolution_support import ingest_auth as ingest_auth
from tests.unit_resolution_support import prepare_catalog

# 0.1 h and 7.3 h land between microseconds, where the rounding rule decides the instant.
HOURS = [0.0, 0.1, 2.0, 7.3]
RELATIVE_CSV = "Time (h),Glucose (g/L)\n" + "".join(
    f"{hour},{10 + index}\n" for index, hour in enumerate(HOURS)
)


@pytest.fixture
def projected_run(ingest_auth, client, monkeypatch) -> UUID:
    prepare_catalog()
    run_id = _create_run("projected series reads")
    _declare_origin(ingest_auth, client, run_id, T0)
    _upload(ingest_auth, client, run_id=run_id, filename="relative.csv", content=RELATIVE_CSV)
    _run_next_job()
    return run_id


def _curated_instants(run_id: UUID) -> list[str]:
    with SessionLocal() as db:
        [channel] = db.scalars(
            select(MeasurementChannel).where(MeasurementChannel.run_id == run_id)
        ).all()
        assert channel.time_source == "projected"
        assert channel.ts_utc is None
        return [
            db.execute(select(literal(T0) + literal(hours) * text("INTERVAL '1 hour'")))
            .scalar_one()
            .isoformat()
            for hours in sorted(channel.time_hours)
        ]


def _compare(ingest_auth, client, run_id: UUID, **selection) -> dict:
    response = client.post(
        "/api/runs/compare",
        json={"series_representation": "acquisition-v2", "run_ids": [str(run_id)], **selection},
        headers={"Authorization": ingest_auth},
    )
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.integration
def test_series_query_returns_the_instants_of_the_curated_rows(client, projected_run, ingest_auth):
    with SessionLocal() as db:
        metric_id = db.scalar(select(MeasurementType.id).where(MeasurementType.code == "glucose"))

    response = client.post(
        "/api/scientific-queries",
        json={
            "kind": "series",
            "series_representation": "acquisition-v1",
            "run_ids": [str(projected_run)],
            "metric_ids": [str(metric_id)],
        },
        headers={"Authorization": ingest_auth},
    )

    assert response.status_code == 200, response.text
    [series] = response.json()["series"]
    assert [stamp.replace("Z", "+00:00") for stamp in series["timestamps"]] == _curated_instants(
        projected_run
    )


@pytest.mark.integration
def test_absolute_alignment_plots_a_projected_series(client, projected_run, ingest_auth):
    body = _compare(ingest_auth, client, projected_run, alignment="absolute")

    assert body["missing_series"] == []
    [series] = body["series"]
    assert series["values"] == [10.0, 11.0, 12.0, 13.0]


@pytest.mark.integration
def test_event_anchor_aligns_a_projected_series(client, projected_run, ingest_auth):
    with SessionLocal() as db:
        db.add(
            RunEvent(
                id=uuid4(),
                run_id=projected_run,
                event_type="inoculation",
                event_ts_utc=T0 + timedelta(hours=2),
                time_source="manual",
            )
        )
        db.commit()

    body = _compare(ingest_auth, client, projected_run, event_anchor_kind="inoculation")

    assert body["missing_series"] == []
    [series] = body["series"]
    assert series["times"] == pytest.approx([hour - 2.0 for hour in HOURS], abs=1e-9)


@pytest.mark.integration
def test_phase_bounded_by_instants_keeps_the_projected_points_inside_it(
    client, projected_run, ingest_auth
):
    with SessionLocal() as db:
        db.add(
            ProcessPhase(
                id=uuid4(),
                run_id=projected_run,
                phase_type="production",
                start_ts_utc=T0 + timedelta(minutes=5),
                end_ts_utc=T0 + timedelta(hours=3),
            )
        )
        db.commit()

    body = _compare(ingest_auth, client, projected_run, phase_filter="production")

    [series] = body["series"]
    assert series["values"] == [11.0, 12.0]
    assert series["summary"] == {
        "last": 12.0,
        "min": 11.0,
        "max": 12.0,
        "mean": 11.5,
        "first_hours": 0.1,
        "last_hours": 2.0,
        "min_hours": 0.1,
        "max_hours": 2.0,
        "last_tie_count": 1,
    }
