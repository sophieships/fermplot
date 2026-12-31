"""Run-origin integration contracts across ingestion, reads, updates, and reprocess."""

from __future__ import annotations

import io
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DataError

from app.core.elapsed import elapsed_hours
from app.db.database import SessionLocal, engine
from app.models.domain import (
    CHANNEL_QUALITY_CODES,
    DataSource,
    IngestionJob,
    MeasurementChannel,
    MeasurementType,
    ProcessPhase,
    Run,
    Sample,
)
from app.services.ingestion_pipeline import IngestionPipeline
from app.services.initiating_authority import host_operator
from app.services.run_origin_sample_hours import RunOriginHoursDisagree
from app.services.run_temporal_boundaries import declare_run_origin
from app.services.run_time_frame_publication import RunOriginChanged, publish_run_time_frame
from app.workers.ingestion import IngestionWorker, enqueue_reprocess_job
from tests.ingestion_job_fixtures import make_ingestion_job_due
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    ingest_session,
    keyed,
    prepare_catalog,
)

T0 = datetime(2025, 1, 1, 8, tzinfo=UTC)


def _create_run(name: str) -> UUID:
    with SessionLocal() as db:
        run = Run(
            workspace_id=INGEST_WORKSPACE_ID,
            name=name,
            status="completed",
            timezone="UTC",
        )
        db.add(run)
        db.commit()
        return run.id


def _upload(auth, client, *, run_id: UUID, filename: str, content: str) -> dict:
    response = client.post(
        "/api/upload",
        data={"run_id": str(run_id), "timezone": "UTC"},
        files={"file": (filename, io.BytesIO(content.encode()), "text/csv")},
        headers=keyed({"Authorization": auth}),
    )
    assert response.status_code == 202, response.text
    return response.json()


def _run_next_job() -> IngestionJob:
    with SessionLocal() as db:
        job = IngestionWorker(db, heartbeat_session_factory=None).run_once()
        assert isinstance(job, IngestionJob)
        assert job.status == "completed"
        return job


def _channel_points(db, **owner) -> list[tuple[float, datetime | None]]:
    """Return the elapsed hours and stored instant of every point, in time order."""
    return sorted(
        (
            (hours, None if channel.ts_utc is None else channel.ts_utc[position])
            for channel in db.query(MeasurementChannel).filter_by(**owner)
            for position, hours in enumerate(channel.time_hours)
        ),
        key=lambda point: point[0],
    )


def _channel_hours(db, **owner) -> list[float]:
    return [hours for hours, _ in _channel_points(db, **owner)]


def _timestamp_csv(start_hour: int) -> str:
    return (
        "Timestamp,OD 600\n"
        f"2025-01-0{1 + start_hour // 24}T08:00:00Z,0.10\n"
        f"2025-01-0{1 + start_hour // 24}T09:00:00Z,0.25\n"
    )


@pytest.mark.integration
@pytest.mark.parametrize("upload_order", [(24, 0), (0, 24)], ids=["late-first", "early-first"])
def test_timestamp_sources_share_origin_in_both_upload_orders(
    requires_postgres,
    client,
    monkeypatch,
    upload_order,
):
    auth = ingest_session()
    run_id = _create_run(f"origin order {upload_order}")
    jobs = []

    for start_hour in upload_order:
        payload = _upload(
            auth,
            client,
            run_id=run_id,
            filename=f"start-{start_hour}.csv",
            content=_timestamp_csv(start_hour),
        )
        jobs.append(_run_next_job())
        with SessionLocal() as db:
            assert db.get_one(Run, run_id).data_revision == len(jobs)
            assert db.get_one(IngestionJob, UUID(payload["job_id"])).status == "completed"

    with SessionLocal() as db:
        run = db.get_one(Run, run_id)
        assert run.origin_ts_utc == T0
        assert run.origin_kind == "derived"
        assert _channel_points(db, run_id=run_id) == [
            (hours, T0 + timedelta(hours=hours)) for hours in (0.0, 1.0, 24.0, 25.0)
        ]
        assert run.data_revision == 2

    parses = [job.step_details["parse"] for job in jobs]
    assert [parse["origin_rebased"] for parse in parses] == [True, upload_order[1] == 0]
    # Rows are rewritten only when the origin moved backwards over rows that were
    # already in another frame; the first origin costs nothing.
    assert [parse["origin_rows_rebased"] > 0 for parse in parses] == [
        False,
        upload_order[1] == 0,
    ]


@pytest.mark.integration
def test_relative_source_stays_unanchored_with_coded_provenance(
    requires_postgres,
    client,
    monkeypatch,
):
    auth = ingest_session()
    run_id = _create_run("historical relative frame")
    payload = _upload(
        auth,
        client,
        run_id=run_id,
        filename="historical-relative.csv",
        content="Time (h),OD 600\n6.5,0.10\n9.0,0.25\n",
    )
    _run_next_job()

    with SessionLocal() as db:
        run = db.get_one(Run, run_id)
        source = db.get_one(DataSource, UUID(payload["data_source_id"]))
        assert (run.origin_ts_utc, run.origin_kind) == (None, None)
        assert (run.run_start_ts_utc, run.run_end_ts_utc) == (None, None)
        assert source.origin_provenance == "relative_frame"
        assert _channel_points(db, run_id=run_id) == [(6.5, None), (9.0, None)]


@pytest.mark.integration
def test_run_data_origin_matches_measurement_elapsed_hours(
    requires_postgres,
    client,
    monkeypatch,
):
    auth = ingest_session()
    run_id = _create_run("run data origin")
    _upload(
        auth,
        client,
        run_id=run_id,
        filename="run-data-origin.csv",
        content=_timestamp_csv(24),
    )
    _run_next_job()

    response = client.get(
        f"/api/runs/{run_id}/data?series_representation=acquisition-v2&max_points=10000",
        headers={"Authorization": auth},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    origin = datetime.fromisoformat(body["origin_ts_utc"])
    with SessionLocal() as db:
        points = _channel_points(db, run_id=run_id)
        assert body["origin_kind"] == "derived"
        assert all(hours == (instant - origin).total_seconds() / 3600 for hours, instant in points)
        assert body["unified_time"] == [0.0, 1.0]
        assert body["reported_variables"][0]["values"] == [0.1, 0.25]
        assert body["variables"] == []
        assert body["eligibility_exclusions"][0]["ineligibility_reason"] == "reported_unit_missing"
        assert body["eligibility_exclusions"][0]["count"] == len(points) == 2


@pytest.mark.integration
def test_declared_origin_rebases_once_and_resists_derived_candidates(
    requires_postgres,
    client,
    monkeypatch,
):
    auth = ingest_session()
    run_id = _create_run("declared origin")
    _upload(
        auth,
        client,
        run_id=run_id,
        filename="declared-late.csv",
        content=_timestamp_csv(24),
    )
    _run_next_job()

    declared = datetime(2025, 1, 1, 0, tzinfo=UTC)
    response = client.patch(
        f"/api/runs/{run_id}",
        json={"origin_ts_utc": declared.isoformat(), "change_reason": "correction"},
        headers={"Authorization": auth, "Idempotency-Key": f"declare-{run_id}"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["result"] == {
        "kind": "run",
        "id": str(run_id),
        "data_revision": "2",
    }
    with SessionLocal() as db:
        run = db.get_one(Run, run_id)
        assert run.data_revision == 2
        assert _channel_hours(db, run_id=run_id) == [32.0, 33.0]

    _upload(
        auth,
        client,
        run_id=run_id,
        filename="declared-earlier.csv",
        content="Timestamp,OD 600\n2024-12-31T23:00:00Z,0.5\n",
    )
    _run_next_job()
    with SessionLocal() as db:
        run = db.get_one(Run, run_id)
        assert (run.origin_ts_utc, run.origin_kind) == (declared, "declared")
        assert run.data_revision == 3


@pytest.mark.integration
def test_reprocess_reproduces_identical_time_hours(
    requires_postgres,
    client,
    monkeypatch,
):
    auth = ingest_session()
    run_id = _create_run("reprocess origin")
    payload = _upload(
        auth,
        client,
        run_id=run_id,
        filename="reprocess-origin.csv",
        content=_timestamp_csv(24),
    )
    _run_next_job()

    source_id = UUID(payload["data_source_id"])
    with SessionLocal() as db:
        before = _channel_points(db, data_source_id=source_id)
        assert [hours for hours, _ in before] == [0.0, 1.0]
        enqueue_reprocess_job(
            db,
            host_operator("tester", INGEST_WORKSPACE_ID),
            data_source_id=str(source_id),
            actor="run-origin-test",
        )
        db.commit()

    _run_next_job()
    with SessionLocal() as db:
        assert _channel_points(db, data_source_id=source_id) == before
        assert db.get_one(Run, run_id).origin_ts_utc == T0.replace(day=2)


@pytest.mark.integration
def test_phase_and_sample_hours_follow_an_earlier_origin(
    requires_postgres,
    client,
    monkeypatch,
):
    """Rows the frontend reads by elapsed hours must move with the origin (#633 rework 4)."""
    auth = ingest_session()
    run_id = _create_run("phase rebase")
    _upload(
        auth,
        client,
        run_id=run_id,
        filename="phase-late.csv",
        content=_timestamp_csv(24),
    )
    _run_next_job()

    january_2 = datetime(2025, 1, 2, 8, tzinfo=UTC)
    with SessionLocal() as db:
        assert db.get_one(Run, run_id).origin_ts_utc == january_2
        db.add(
            ProcessPhase(
                run_id=run_id,
                phase_type="production",
                start_ts_utc=january_2 + timedelta(hours=24),
                end_ts_utc=january_2 + timedelta(hours=30),
                start_time_hours=24.0,
                end_time_hours=30.0,
            )
        )
        # One bound absolute, one relative: chk_process_phases_time_order compares
        # the relative pair, so both have to leave in the same frame.
        db.add(
            ProcessPhase(
                run_id=run_id,
                phase_type="batch",
                start_ts_utc=january_2,
                end_ts_utc=None,
                start_time_hours=0.0,
                end_time_hours=6.0,
            )
        )
        db.add(
            Sample(
                run_id=run_id,
                sample_code="S1",
                sample_ts_utc=january_2 + timedelta(hours=24),
                sample_time_hours=24.0,
            )
        )
        db.commit()

    _upload(
        auth,
        client,
        run_id=run_id,
        filename="phase-early.csv",
        content=_timestamp_csv(0),
    )
    _run_next_job()

    with SessionLocal() as db:
        assert db.get_one(Run, run_id).origin_ts_utc == T0
        phases = {
            phase.phase_type: phase
            for phase in db.query(ProcessPhase).filter(ProcessPhase.run_id == run_id)
        }
        sample = db.query(Sample).filter(Sample.run_id == run_id).one()
        production = phases["production"]
        assert (production.start_time_hours, production.end_time_hours) == (48.0, 54.0)
        mixed = phases["batch"]
        assert (mixed.start_time_hours, mixed.end_time_hours) == (24.0, 30.0)
        assert sample.sample_time_hours == 48.0


@pytest.mark.integration
def test_a_failed_generation_leaves_the_run_time_frame_untouched(
    requires_postgres,
    client,
    monkeypatch,
):
    """Parsing reads the origin; only a published generation may move it (#633 rework 1)."""
    auth = ingest_session()
    run_id = _create_run("failed generation origin")
    _upload(
        auth,
        client,
        run_id=run_id,
        filename="published-late.csv",
        content=_timestamp_csv(24),
    )
    _run_next_job()

    with SessionLocal() as db:
        before = _run_time_frame(db, run_id)

    _upload(
        auth,
        client,
        run_id=run_id,
        filename="unmapped-early.csv",
        content="Timestamp,Qqzz Widget Index\n2025-01-01T08:00:00Z,0.10\n",
    )
    with SessionLocal() as db:
        failed = IngestionWorker(db, heartbeat_session_factory=None).run_once()
        assert failed is not None
        assert failed.status == "dead_letter"

    with SessionLocal() as db:
        assert _run_time_frame(db, run_id) == before


def _run_time_frame(db, run_id: UUID) -> tuple:
    run = db.get_one(Run, run_id)
    return (
        run.origin_ts_utc,
        run.origin_kind,
        run.run_start_ts_utc,
        run.run_end_ts_utc,
        run.data_revision,
        _channel_points(db, run_id=run_id),
    )


def _glucose_csv(day: int) -> str:
    return f"Timestamp,Glucose (g/L)\n2025-01-0{day}T08:00:00Z,1.0\n2025-01-0{day}T09:30:00Z,2.0\n"


def _after_parsing(monkeypatch, change) -> None:
    """Run ``change`` once, after the next parse read the run's origin and before it publishes."""
    from app.core.csv_processor import CSVProcessor

    parse = CSVProcessor.parse_to_raw
    pending = [change]

    def parse_then_change(self, *args, **kwargs):
        result = parse(self, *args, **kwargs)
        while pending:
            pending.pop()()
        return result

    monkeypatch.setattr(CSVProcessor, "parse_to_raw", parse_then_change)


def _retry_after_the_origin_moved(auth, client, job_id: str) -> IngestionJob:
    """Run an attempt that meets a moved origin, check it waits to retry, and run the retry."""
    with SessionLocal() as db:
        with pytest.raises(RunOriginChanged):
            IngestionWorker(db, heartbeat_session_factory=None).run_once()
    waiting = client.get(f"/api/ingestions/{job_id}", headers={"Authorization": auth}).json()
    assert (waiting["status"], waiting["error_code"]) == ("pending", "run_origin_changed")
    make_ingestion_job_due(engine, job_id)
    return _run_next_job()


def _published_frame(auth, client, run_id: UUID) -> tuple[datetime, str, list[float], list[float]]:
    """Return the run's origin, its kind, each point's hours and each point's instant less it."""
    run = client.get(f"/api/runs/{run_id}", headers={"Authorization": auth}).json()
    origin = datetime.fromisoformat(run["origin_ts_utc"])
    points = sorted(
        (hours, datetime.fromisoformat(stamp))
        for series in _glucose_series(auth, client, run_id)
        for hours, stamp in zip(series["times"], series["timestamps"], strict=True)
    )
    return (
        origin,
        run["origin_kind"],
        [hours for hours, _ in points],
        [elapsed_hours(instant, origin) for _, instant in points],
    )


@pytest.mark.integration
def test_an_origin_declared_while_parsing_is_the_origin_of_the_published_hours(
    requires_postgres, client, monkeypatch
):
    auth = ingest_session()
    prepare_catalog()
    run_id = _create_run("origin declared while parsing")
    _declare_origin(auth, client, run_id, T0)
    payload = _upload(
        auth, client, run_id=run_id, filename="declared-while-parsing.csv", content=_glucose_csv(2)
    )
    declared = T0 + timedelta(hours=6)
    _after_parsing(monkeypatch, lambda: _declare_origin(auth, client, run_id, declared))

    job = _retry_after_the_origin_moved(auth, client, payload["job_id"])

    origin, kind, hours, from_origin = _published_frame(auth, client, run_id)
    assert (origin, kind) == (declared, "declared")
    assert hours == from_origin == [18.0, 19.5]
    assert job.step_details["parse"]["origin_ts_utc"] == declared.isoformat()


@pytest.mark.integration
def test_a_derived_origin_moved_while_parsing_is_the_origin_of_the_published_hours(
    requires_postgres, client, monkeypatch
):
    auth = ingest_session()
    prepare_catalog()
    run_id = _create_run("derived origin moved while parsing")
    _upload(auth, client, run_id=run_id, filename="day-two.csv", content=_glucose_csv(2))
    _run_next_job()
    payload = _upload(
        auth, client, run_id=run_id, filename="day-three.csv", content=_glucose_csv(3)
    )

    def publish_an_earlier_source():
        _upload(auth, client, run_id=run_id, filename="day-one.csv", content=_glucose_csv(1))
        _run_next_job()

    _after_parsing(monkeypatch, publish_an_earlier_source)

    job = _retry_after_the_origin_moved(auth, client, payload["job_id"])

    origin, kind, hours, from_origin = _published_frame(auth, client, run_id)
    assert (origin, kind) == (T0, "derived")
    assert hours == from_origin == [0.0, 1.5, 24.0, 25.5, 48.0, 49.5]
    assert job.step_details["parse"]["origin_ts_utc"] == T0.isoformat()


@pytest.mark.integration
def test_publication_compares_the_locked_origin_not_the_one_its_session_holds(
    requires_postgres, monkeypatch
):
    ingest_session()
    run_id = _create_run("origin held by the publishing session")
    with SessionLocal() as publisher:
        held = publisher.get_one(Run, run_id)
        with SessionLocal() as declarer:
            declare_run_origin(declarer, declarer.get(Run, run_id), T0)
            declarer.commit()

        with pytest.raises(RunOriginChanged):
            publish_run_time_frame(publisher, run_id, None, (held.origin_ts_utc, held.origin_kind))


@pytest.mark.integration
@pytest.mark.parametrize("origin_kind", ["derived", "declared"])
def test_first_origin_projects_existing_timestamp_only_sample(
    requires_postgres, client, monkeypatch, tmp_path, origin_kind
):

    auth = ingest_session()
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    run_id = _create_run("timestamp sample before origin")
    headers = {"Authorization": auth}
    response = client.post(
        f"/api/runs/{run_id}/samples",
        headers=keyed(headers),
        json={
            "sample_code": "timestamp-first",
            "sample_ts_utc": (T0 + timedelta(hours=2)).isoformat(),
        },
    )
    assert response.status_code == 201, response.text
    sample_id = response.json()["result"]["id"]
    assert (
        client.get(f"/api/samples/{sample_id}", headers=headers).json()["sample_time_hours"] is None
    )
    revision = int(response.json()["result"]["data_revision"])
    if origin_kind == "derived":
        _upload(auth, client, run_id=run_id, filename="first-origin.csv", content=_timestamp_csv(0))
        _run_next_job()
    else:
        declared = client.patch(
            f"/api/runs/{run_id}",
            headers={**headers, "Idempotency-Key": f"sample-origin-{run_id}"},
            json={"origin_ts_utc": T0.isoformat(), "change_reason": "correction"},
        )
        assert declared.status_code == 200, declared.text
    with SessionLocal() as db:
        sample = db.query(Sample).filter(Sample.run_id == run_id).one()
        assert sample.sample_time_hours == 2.0
        assert db.get_one(Run, run_id).data_revision == revision + 1


def _create_sample(auth, client, run_id: UUID, code: str, instant: datetime, hours) -> str:
    response = client.post(
        f"/api/runs/{run_id}/samples",
        headers=keyed({"Authorization": auth}),
        json={
            "sample_code": code,
            "sample_ts_utc": instant.isoformat(),
            "sample_time_hours": hours,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["result"]["id"]


def _sample_hours(run_id: UUID) -> dict[str, float | None]:
    with SessionLocal() as db:
        return {
            sample.sample_code: sample.sample_time_hours
            for sample in db.query(Sample).filter(Sample.run_id == run_id)
        }


@pytest.mark.integration
def test_a_first_derived_origin_refuses_samples_whose_supplied_hours_disagree(
    requires_postgres, client, monkeypatch, tmp_path
):
    auth = ingest_session()
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    run_id = _create_run("supplied hours before origin")
    late = _create_sample(auth, client, run_id, "late", T0 + timedelta(hours=3), 5.0)
    early = _create_sample(auth, client, run_id, "early", T0 + timedelta(hours=1), 0.5)
    _create_sample(auth, client, run_id, "agrees", T0 + timedelta(hours=2), 2.0)
    _create_sample(auth, client, run_id, "unplaced", T0 + timedelta(hours=4), None)
    stored = {"late": 5.0, "early": 0.5, "agrees": 2.0, "unplaced": None}
    with SessionLocal() as db:
        before = _run_time_frame(db, run_id)
    assert before[0] is None

    payload = _upload(
        auth, client, run_id=run_id, filename="first-origin.csv", content=_timestamp_csv(0)
    )
    with SessionLocal() as db:
        with pytest.raises(RunOriginHoursDisagree):
            IngestionWorker(db, heartbeat_session_factory=None).run_once()

    job_id = payload["job_id"]
    headers = {"Authorization": auth}
    job = client.get(f"/api/ingestions/{job_id}", headers=headers).json()
    assert (job["status"], job["error_code"]) == ("dead_letter", "run_origin_hours_disagree")
    assert job["safe_error_message"] == (
        "Stored sample hours disagree with the origin this file gives the run, "
        "2025-01-01T08:00:00+00:00. "
        f"Sample 'early' ({early}): 0.5 h supplied, 1.0 h from its timestamp. "
        f"Sample 'late' ({late}): 5.0 h supplied, 3.0 h from its timestamp. "
        "Correct the samples or declare the run's origin, then try again."
    )
    with SessionLocal() as db:
        detail = db.get_one(IngestionJob, UUID(job_id)).error_detail
        assert detail is not None
        assert detail["conflicts"] == [
            {
                "kind": "sample",
                "id": early,
                "sample_code": "early",
                "supplied_hours": 0.5,
                "derived_hours": 1.0,
            },
            {
                "kind": "sample",
                "id": late,
                "sample_code": "late",
                "supplied_hours": 5.0,
                "derived_hours": 3.0,
            },
        ]
        assert _run_time_frame(db, run_id) == before
    assert _sample_hours(run_id) == stored

    _declare_origin(auth, client, run_id, T0)
    retried = client.post(f"/api/ingestions/{job_id}/retry", headers=keyed(headers))
    assert retried.status_code in {200, 202}, retried.text
    _run_next_job()
    with SessionLocal() as db:
        assert _channel_hours(db, run_id=run_id) == [0.0, 1.0]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("supplied", "accepted"),
    [(3.001, True), (2.999, True), (3.00101, False), (2.99899, False)],
)
def test_a_first_derived_origin_holds_supplied_hours_to_the_tolerance(
    requires_postgres, client, supplied, accepted
):
    auth = ingest_session()
    run_id = _create_run(f"supplied hours at tolerance {supplied}")
    _create_sample(auth, client, run_id, "S1", T0 + timedelta(hours=3), supplied)

    with SessionLocal() as db:
        if accepted:
            publish_run_time_frame(db, run_id, T0, (None, None))
            db.commit()
        else:
            with pytest.raises(RunOriginHoursDisagree):
                publish_run_time_frame(db, run_id, T0, (None, None))
            db.commit()

    with SessionLocal() as db:
        assert db.get_one(Run, run_id).origin_ts_utc == (T0 if accepted else None)
    assert _sample_hours(run_id) == {"S1": supplied}


PROJECTED_HOURS = [-9961.823156372362, -0.0000000001388888888888889, 3776.1851204543054]


def _glucose_series(auth, client, run_id: UUID) -> list[dict]:
    with SessionLocal() as db:
        metric_id = db.query(MeasurementType.id).filter(MeasurementType.code == "glucose").scalar()
    response = client.post(
        "/api/scientific-queries",
        json={
            "kind": "series",
            "series_representation": "acquisition-v1",
            "run_ids": [str(run_id)],
            "metric_ids": [str(metric_id)],
        },
        headers={"Authorization": auth},
    )
    assert response.status_code == 200, response.text
    return response.json()["series"]


def _glucose_instants(auth, client, run_id: UUID) -> list[datetime | None]:
    [series] = _glucose_series(auth, client, run_id)
    assert series["times"] == PROJECTED_HOURS
    return [
        None if stamp is None else datetime.fromisoformat(stamp) for stamp in series["timestamps"]
    ]


def _sql_projection(origin: datetime) -> list[datetime]:
    from sqlalchemy import literal, select

    with SessionLocal() as db:
        return [
            db.scalar(select(literal(origin) + literal(hours) * text("INTERVAL '1 hour'")))
            for hours in PROJECTED_HOURS
        ]


@pytest.mark.integration
@pytest.mark.parametrize("predeclared", [False, True])
def test_relative_projection_matches_sql_before_and_after_origin_declaration(
    requires_postgres, client, monkeypatch, predeclared
):
    auth = ingest_session()
    prepare_catalog()
    run_id = _create_run("relative projection precision")
    if predeclared:
        _declare_origin(auth, client, run_id, T0)
    payload = _upload(
        auth,
        client,
        run_id=run_id,
        filename="projection.csv",
        content="Time (h),Glucose (g/L)\n" + "".join(f"{hour},30\n" for hour in PROJECTED_HOURS),
    )
    job = _run_next_job()
    assert job.step_details["parse"]["relative_rows_projected"] == 0
    source_id = UUID(payload["data_source_id"])
    with SessionLocal() as db:
        assert db.get_one(DataSource, source_id).origin_provenance == "relative_frame"
        [channel] = db.query(MeasurementChannel).filter_by(data_source_id=source_id)
        assert (channel.time_source, channel.ts_utc, channel.timezone) == (
            "projected" if predeclared else "export",
            None,
            None,
        )
    assert _glucose_instants(auth, client, run_id) == (
        _sql_projection(T0) if predeclared else [None] * 3
    )

    next_origin = T0 + timedelta(days=1)
    _declare_origin(auth, client, run_id, next_origin)
    with SessionLocal() as db:
        [channel] = db.query(MeasurementChannel).filter_by(data_source_id=source_id)
        assert (channel.time_source, channel.ts_utc) == ("projected", None)
        assert channel.time_hours == PROJECTED_HOURS
    assert _glucose_instants(auth, client, run_id) == _sql_projection(next_origin)


RELATIVE_DUPLICATE_CSV = "Time (h),OD 600\n0,0.1\n0.5,0.2\n0.5,0.3\n"


def _declare_origin(auth, client, run_id: UUID, origin: datetime) -> None:
    response = client.patch(
        f"/api/runs/{run_id}",
        json={"origin_ts_utc": origin.isoformat(), "change_reason": "correction"},
        headers={"Authorization": auth, "Idempotency-Key": f"declare-{run_id}-{origin:%s}"},
    )
    assert response.status_code == 200, response.text


def _relative_duplicates(db, source_id: UUID) -> tuple:
    """Return the channel's time source and instants, then each point in row order."""
    [channel] = db.query(MeasurementChannel).filter_by(data_source_id=source_id)
    return (
        channel.time_source,
        channel.ts_utc,
        [
            (
                channel.time_hours[position],
                channel.value[position],
                CHANNEL_QUALITY_CODES[channel.quality[position]],
                [flag["rule"] for flag in (channel.flag_detail or {}).get(str(row), [])],
            )
            for position, row in enumerate(channel.row_index)
        ],
    )


def _duplicates(time_source: str) -> tuple:
    return (
        time_source,
        None,
        [
            (0.0, 0.1, "good", []),
            (0.5, 0.2, "suspect", ["duplicate_timestamp"]),
            (0.5, 0.3, "suspect", ["duplicate_timestamp"]),
        ],
    )


@pytest.mark.integration
def test_relative_duplicates_ingest_and_reprocess_under_a_declared_origin(
    requires_postgres, client, monkeypatch
):
    """A projected instant is not a source instant, so it carries no uniqueness."""
    auth = ingest_session()
    run_id = _create_run("declared origin before relative duplicates")
    _declare_origin(auth, client, run_id, T0)
    payload = _upload(
        auth,
        client,
        run_id=run_id,
        filename="relative-duplicates.csv",
        content=RELATIVE_DUPLICATE_CSV,
    )
    _run_next_job()

    source_id = UUID(payload["data_source_id"])
    with SessionLocal() as db:
        assert _relative_duplicates(db, source_id) == _duplicates("projected")
        enqueue_reprocess_job(
            db,
            host_operator("tester", INGEST_WORKSPACE_ID),
            data_source_id=str(source_id),
            actor="run-origin-test",
        )
        db.commit()

    _run_next_job()
    with SessionLocal() as db:
        assert _relative_duplicates(db, source_id) == _duplicates("projected")


@pytest.mark.integration
def test_declaring_and_redeclaring_an_origin_keeps_relative_duplicates(
    requires_postgres, client, monkeypatch
):
    auth = ingest_session()
    run_id = _create_run("relative duplicates before origin")
    payload = _upload(
        auth,
        client,
        run_id=run_id,
        filename="relative-duplicates.csv",
        content=RELATIVE_DUPLICATE_CSV,
    )
    _run_next_job()
    source_id = UUID(payload["data_source_id"])
    with SessionLocal() as db:
        assert _relative_duplicates(db, source_id) == _duplicates("export")

    _declare_origin(auth, client, run_id, T0)
    with SessionLocal() as db:
        assert _relative_duplicates(db, source_id) == _duplicates("projected")
        assert db.get_one(Run, run_id).run_end_ts_utc == T0 + timedelta(minutes=30)

    later = datetime(2025, 1, 2, 8, tzinfo=UTC)
    _declare_origin(auth, client, run_id, later)
    with SessionLocal() as db:
        assert _relative_duplicates(db, source_id) == _duplicates("projected")
        assert db.get_one(Run, run_id).run_end_ts_utc == later + timedelta(minutes=30)


@pytest.mark.integration
def test_a_database_error_during_ingestion_is_recorded_as_itself(
    requires_postgres, client, monkeypatch
):
    """The failure audit must not run in the aborted transaction and mask the cause."""

    def divide_by_zero(self, job, data_source, parsed_origin):
        self._db.execute(text("SELECT 1 / 0"))

    monkeypatch.setattr(IngestionPipeline, "_publish_run_time_axis", divide_by_zero)
    auth = ingest_session()
    run_id = _create_run("database error during ingestion")
    payload = _upload(
        auth, client, run_id=run_id, filename="database-error.csv", content=RELATIVE_DUPLICATE_CSV
    )
    with SessionLocal() as db:
        with pytest.raises(DataError, match="division by zero"):
            IngestionWorker(db, heartbeat_session_factory=None).run_once()

    with SessionLocal() as db:
        job = db.get_one(IngestionJob, UUID(payload["job_id"]))
        assert (job.status, job.last_error_type) == ("pending", "DataError")
        assert job.error_detail["code"] == "ingestion_worker_failed"
        assert "division by zero" in job.last_error_message
        assert db.query(MeasurementChannel).filter(MeasurementChannel.run_id == run_id).count() == 0
