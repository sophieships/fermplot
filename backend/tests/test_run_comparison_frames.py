"""PostgreSQL coverage for the single coordinate frame of an event-anchored comparison."""

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from tests.scientific_read_fixtures import establish_scientific_read_fixture

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.main import app
from app.models.domain import Measurement, MeasurementType, Run, RunEvent

METRIC_CODE = "frame_alpha"
ANCHOR = "inoculation"
BASE_TS = datetime(2026, 5, 1, 12, tzinfo=timezone.utc)
CALENDAR_SHIFT = timedelta(days=37, hours=5, minutes=13)
FILE_FRAME_SHIFT = 9.0


@dataclass(frozen=True)
class Cohort:
    """Run ids of one seeded cohort, one run per alignment case."""

    anchored: str
    no_anchor: str
    partial: str
    declared_partial: str
    projected: str


def _metric_type(db: Session) -> MeasurementType:
    existing = db.query(MeasurementType).filter(MeasurementType.code == METRIC_CODE).one_or_none()
    if existing is not None:
        return existing
    metric = MeasurementType(id=uuid4(), code=METRIC_CODE, name="Frame Alpha", current_version=1)
    db.add(metric)
    db.flush()
    return metric


def _run(db: Session, name: str, origin: datetime | None = None) -> Run:
    run = Run(
        id=uuid4(),
        workspace_id=DEVELOPMENT_SANDBOX_ID,
        name=name,
        status="completed",
        origin_ts_utc=origin,
        origin_kind="declared" if origin is not None else None,
    )
    db.add(run)
    db.flush()
    return run


def _measurement(run: Run, metric_id, time_hours: float, value: float, ts_utc: datetime | None):
    return Measurement(
        id=uuid4(),
        workspace_id=DEVELOPMENT_SANDBOX_ID,
        run_id=run.id,
        measurement_type_id=metric_id,
        measurement_type_version=1,
        time_hours=time_hours,
        ts_utc=ts_utc,
        quality="good",
        value_numeric=value,
    )


def _seed_cohort(database_url: str, shift: timedelta, file_hours_offset: float = 0.0) -> Cohort:
    """Seed one cohort `shift` later on the calendar, its file-relative hours rebased.

    `file_hours_offset` moves only the rows a `Time (h)` source contributed, which carry
    no instant and are in the file's own frame, not the run's calendar.
    """
    origin = BASE_TS + shift
    anchor_ts = origin + timedelta(hours=1)
    engine = create_engine(database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            metric_id = _metric_type(db).id

            anchored = _run(db, f"Anchored {shift}")
            no_anchor = _run(db, f"No anchor {shift}")
            partial = _run(db, f"Partial {shift}")
            declared_partial = _run(db, f"Declared partial {shift}", origin=origin)
            projected = _run(db, f"Projected {shift}", origin=origin)

            for run in (anchored, partial, declared_partial, projected):
                db.add(
                    RunEvent(
                        id=uuid4(),
                        run_id=run.id,
                        event_type=ANCHOR,
                        event_ts_utc=anchor_ts,
                        time_source="manual",
                    )
                )

            db.add_all(
                [
                    _measurement(anchored, metric_id, 1.0, 0.5, origin + timedelta(hours=1)),
                    _measurement(anchored, metric_id, 3.0, 1.5, origin + timedelta(hours=3)),
                    _measurement(anchored, metric_id, 8.0, 2.5, origin + timedelta(hours=8)),
                    _measurement(no_anchor, metric_id, 2.0, 0.8, origin + timedelta(hours=2)),
                    _measurement(partial, metric_id, 2.0, 0.9, origin + timedelta(hours=2)),
                    _measurement(partial, metric_id, 22.0 + file_hours_offset, 1.9, None),
                    _measurement(
                        declared_partial, metric_id, 2.0, 0.6, origin + timedelta(hours=2)
                    ),
                    _measurement(declared_partial, metric_id, 22.0 + file_hours_offset, 1.6, None),
                    _measurement(projected, metric_id, 2.0, 0.7, origin + timedelta(hours=2)),
                    _measurement(projected, metric_id, 6.0, 1.7, origin + timedelta(hours=6)),
                ]
            )
            establish_scientific_read_fixture(
                db, run_ids=db.scalars(select(Measurement.run_id).distinct()).all()
            )
            db.commit()
            return Cohort(
                anchored=str(anchored.id),
                no_anchor=str(no_anchor.id),
                partial=str(partial.id),
                declared_partial=str(declared_partial.id),
                projected=str(projected.id),
            )
    finally:
        engine.dispose()


def _compare(client: TestClient, run_ids: list[str], **overrides):
    body = {
        "series_representation": "acquisition-v1",
        "run_ids": run_ids,
        "metrics": [METRIC_CODE],
        "event_anchor": ANCHOR,
        **overrides,
    }
    return client.post("/api/runs/compare", json=body)


def _curves(payload: dict) -> str:
    """Series JSON with `run_id` and each point's `ts_utc` dropped."""
    curves = []
    for series in payload["series"]:
        curve = {
            key: value
            for key, value in series.items()
            if key not in {"run_id", "series_id", "acquisition_id", "descriptor"}
        }
        curve["points"] = [
            {
                key: value
                for key, value in point.items()
                if key not in {"ts_utc", "observation_origin"}
            }
            for point in series["points"]
        ]
        curves.append(curve)
    return json.dumps(curves, sort_keys=True)


def _missing(payload: dict) -> list[tuple[str, str]]:
    return [(entry["run_id"], entry["reason"]) for entry in payload["missing_series"]]


def _missing_roles(cohort: Cohort, payload: dict) -> list[tuple[str, str]]:
    """Exclusions as (role, reason) pairs, so two separately seeded cohorts compare."""
    roles = {
        cohort.anchored: "anchored",
        cohort.no_anchor: "no_anchor",
        cohort.partial: "partial",
        cohort.declared_partial: "declared_partial",
        cohort.projected: "projected",
    }
    return [(roles[entry["run_id"]], entry["reason"]) for entry in payload["missing_series"]]


@pytest.fixture
def compare_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")


@pytest.mark.integration
def test_shifting_the_calendar_and_the_file_frame_leaves_curves_identical(
    guarded_database,
    compare_env,
):
    base = _seed_cohort(guarded_database.database_url, timedelta(0))
    # Two independent moves in one cohort: every instant is CALENDAR_SHIFT later, and the
    # rows that carry no instant are FILE_FRAME_SHIFT further into their own file's frame.
    # An anchored curve is built from persisted instants alone, so neither move reaches it,
    # and a per-point fallback onto the file frame would show up as a moved curve (#638).
    shifted = _seed_cohort(
        guarded_database.database_url, CALENDAR_SHIFT, file_hours_offset=FILE_FRAME_SHIFT
    )
    base_ids = [base.anchored, base.no_anchor, base.partial, base.declared_partial, base.projected]
    shifted_ids = [
        shifted.anchored,
        shifted.no_anchor,
        shifted.partial,
        shifted.declared_partial,
        shifted.projected,
    ]

    with TestClient(app) as client:
        base_response = _compare(client, base_ids)
        shifted_response = _compare(client, shifted_ids)

    assert base_response.status_code == 200, base_response.text
    assert shifted_response.status_code == 200, shifted_response.text
    base_body = base_response.json()
    shifted_body = shifted_response.json()
    assert _curves(base_body) == _curves(shifted_body)
    assert [series["frame"] for series in base_body["series"]] == [
        "anchor_relative",
        "anchor_relative",
    ]
    # The exclusions are part of the invariant: a shifted calendar drops the same runs, in order.
    assert _missing_roles(base, base_body) == _missing_roles(shifted, shifted_body)
    assert _missing_roles(base, base_body) == [
        ("no_anchor", "missing_anchor"),
        ("partial", "missing_absolute_timestamps"),
        ("declared_partial", "missing_absolute_timestamps"),
    ]


@pytest.mark.integration
def test_a_run_without_the_anchor_is_excluded_with_a_reason(guarded_database, compare_env):
    cohort = _seed_cohort(guarded_database.database_url, timedelta(0))

    with TestClient(app) as client:
        response = _compare(client, [cohort.anchored, cohort.no_anchor])

    assert response.status_code == 200, response.text
    body = response.json()
    assert [series["run_id"] for series in body["series"]] == [cohort.anchored]
    assert _missing(body) == [(cohort.no_anchor, "missing_anchor")]
    assert [warning["code"] for warning in body["warnings"]] == ["missing_anchor"]


@pytest.mark.integration
def test_partial_timestamps_without_an_origin_exclude_the_whole_series(
    guarded_database,
    compare_env,
):
    cohort = _seed_cohort(guarded_database.database_url, timedelta(0))

    with TestClient(app) as client:
        response = _compare(client, [cohort.partial])
        strict = _compare(client, [cohort.partial], compatibility_mode="strict")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["series"] == []
    assert _missing(body) == [(cohort.partial, "missing_absolute_timestamps")]

    assert strict.status_code == 422, strict.text
    assert strict.json()["detail"]["warnings"][0]["code"] == "missing_absolute_timestamps"


@pytest.mark.integration
def test_projected_rows_align_and_a_null_timestamp_excludes_the_series(
    guarded_database,
    compare_env,
):
    cohort = _seed_cohort(guarded_database.database_url, timedelta(0))

    with TestClient(app) as client:
        response = _compare(client, [cohort.projected, cohort.declared_partial])

    assert response.status_code == 200, response.text
    body = response.json()
    series = body["series"][0]
    assert [item["run_id"] for item in body["series"]] == [cohort.projected]
    assert series["frame"] == "anchor_relative"
    assert series["anchor_event_type"] == ANCHOR
    # Both rows carry a persisted ts_utc, the second written when the declared origin
    # projected the run's relative-frame rows at ingestion; the anchor is one hour in.
    assert [point["time_hours"] for point in series["points"]] == [1.0, 5.0]
    assert _missing(body) == [(cohort.declared_partial, "missing_absolute_timestamps")]


@pytest.mark.integration
def test_the_anchor_is_the_earliest_timed_event_of_any_case(guarded_database, compare_env):
    origin = BASE_TS
    timed_id = uuid4()
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            metric_id = _metric_type(db).id
            run = _run(db, "Untimed first", origin=origin)
            db.add_all(
                [
                    RunEvent(
                        id=uuid4(),
                        run_id=run.id,
                        event_type=ANCHOR,
                        event_ts_utc=None,
                        time_source="manual",
                    ),
                    RunEvent(
                        id=timed_id,
                        run_id=run.id,
                        event_type="Inoculation",
                        event_ts_utc=origin + timedelta(hours=2),
                        time_source="manual",
                    ),
                    _measurement(run, metric_id, 2.0, 0.5, origin + timedelta(hours=2)),
                    _measurement(run, metric_id, 5.0, 1.5, origin + timedelta(hours=5)),
                ]
            )
            establish_scientific_read_fixture(db, run_ids=[run.id])
            db.commit()
            run_id = str(run.id)
    finally:
        engine.dispose()

    with TestClient(app) as client:
        response = _compare(client, [run_id])

    assert response.status_code == 200, response.text
    (series,) = response.json()["series"]
    view = series["descriptor"]["view"]
    assert view["anchor_event_id"] == str(timed_id)
    assert datetime.fromisoformat(view["anchor_ts_utc"]) == datetime(
        2026, 5, 1, 14, tzinfo=timezone.utc
    )
    assert [point["time_hours"] for point in series["points"]] == [0.0, 3.0]


@pytest.mark.integration
@pytest.mark.parametrize("stored_type", [" Inoculation ", "\tInoculation"])
def test_an_anchor_stored_with_padding_still_anchors_the_run(
    guarded_database, compare_env, stored_type
):
    origin = BASE_TS
    anchor_id = uuid4()
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            metric_id = _metric_type(db).id
            run = _run(db, "Padded anchor", origin=origin)
            db.add_all(
                [
                    RunEvent(
                        id=anchor_id,
                        run_id=run.id,
                        event_type=stored_type,
                        event_ts_utc=origin + timedelta(hours=3),
                        time_source="manual",
                    ),
                    _measurement(run, metric_id, 3.0, 0.5, origin + timedelta(hours=3)),
                    _measurement(run, metric_id, 7.0, 1.5, origin + timedelta(hours=7)),
                ]
            )
            establish_scientific_read_fixture(db, run_ids=[run.id])
            db.commit()
            run_id = str(run.id)
    finally:
        engine.dispose()

    with TestClient(app) as client:
        response = _compare(client, [run_id])

    assert response.status_code == 200, response.text
    (series,) = response.json()["series"]
    view = series["descriptor"]["view"]
    assert view["anchor_event_id"] == str(anchor_id)
    assert datetime.fromisoformat(view["anchor_ts_utc"]) == datetime(
        2026, 5, 1, 15, tzinfo=timezone.utc
    )
    assert [point["time_hours"] for point in series["points"]] == [0.0, 4.0]
