"""Shared response authoring, catalogue and worker claim fixtures."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from functools import partial
from threading import Event, Thread
from time import monotonic, sleep
from types import SimpleNamespace
from unittest import mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.job_status import JobState
from app.core.rate_limit import limiter
from app.core.response_job_status import RESPONSE_TRANSIENT_FAILURES
from app.db.engines import create_utc_engine
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    AuditLog,
    Job,
    MeasurementType,
    ResponseJob,
    Run,
    Unit,
)
from app.schemas.catalogue_readiness import PilotCataloguePlan
from app.schemas.experiment_responses import SystemRefreshRequest
from app.services.catalogue_readiness import catalogue_snapshot, load_bounded_catalogue
from app.services.pilot_catalogue_plans import register_pilot_plan
from app.services.system_recompute import execute_system_command
from app.workers import job_queue, job_threads
from app.workers.attempt_updates import control_engine
from app.workers.job_kinds import JobKind
from app.workers.job_loop import KindLoop
from app.workers.job_queue import JobClaim, JobRefused, transact
from app.workers.response_control import RESPONSE_KIND, run_attempt
from app.workers.response_publication import ResponseGuard
from tests.retained_execution_fixtures import attach_retained_source, retained_run

IN_PROCESS_WALL_SECONDS = 600


@pytest.fixture
def resolver_without_choices(monkeypatch):
    from app.services import retained_execution
    from app.services.scientific_methods import version_digest

    with monkeypatch.context() as previous_release:
        previous_release.setattr(retained_execution, "RESOLVER_VERSION", 10)
        previous_release.setattr(
            retained_execution, "RESOLVER_IMPLEMENTATION_DIGEST", version_digest("resolver", 10)
        )
        previous_release.setattr(retained_execution, "result_choices", lambda *_: None)
        yield previous_release


APPLICATION_CLOCK_SKEW = timedelta(hours=1)


def skewed_application_clock(
    patch: pytest.MonkeyPatch, *, skew: timedelta = APPLICATION_CLOCK_SKEW
) -> None:
    """Run the application host's clock ``skew`` off; every app clock read goes through it."""
    from app.core import clock

    class _SkewedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + skew

    patch.setattr(clock, "datetime", _SkewedDatetime)


def database_clock(engine) -> datetime:
    """Read the database wall clock through its own session."""
    with Session(engine) as db:
        return db.scalar(select(func.clock_timestamp()))


_ATTEMPT_INSTANTS = (
    "claimed_at",
    "sql_deadline_at",
    "wall_deadline_at",
    "lease_expires_at",
    "heartbeat_at",
)


@pytest.fixture
def backdate_attempt(backdate_row):
    """Return a function that moves one attempt's claim, lease and deadlines ``age`` back."""

    def backdate(model, attempt_id: UUID, age: timedelta) -> None:
        backdate_row(
            model.__tablename__,
            attempt_id,
            age,
            *(column for column in _ATTEMPT_INSTANTS if column in model.__table__.c),
        )

    return backdate


@pytest.fixture
def responses(guarded_database, monkeypatch, api_client, principal_factory):
    limiter.reset()
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    engine = create_utc_engine(guarded_database.database_url)
    with Session(engine) as db:
        seed_development(db)
        unit = Unit(
            id=uuid4(), symbol="g/L-synthetic", name="synthetic grams per litre", unit_type="test"
        )
        db.add(unit)
        db.flush()
        metric = MeasurementType(
            id=uuid4(),
            code="synthetic_titer",
            name="Synthetic titer",
            data_type="numeric",
            default_unit_id=unit.id,
            is_active=True,
            is_reviewed=True,
            current_version=1,
        )
        db.add(metric)
        db.commit()
        catalogue = dict(unit_id=unit.id, metric_id=metric.id)
    actor = principal_factory(
        "scientist",
        id=DEVELOPER_USER_ID,
        display_name="Developer",
        principal_type="user",
        roles=["scientist"],
        workspace_id=DEVELOPMENT_SANDBOX_ID,
        workspace_slug="development-sandbox",
        workspace_name="Sandbox",
    )
    try:
        yield api_client(principal=actor), engine, actor, catalogue
    finally:
        engine.dispose()
        limiter.reset()


def _plan(db, catalogue, **overrides) -> PilotCataloguePlan:
    approval = {
        "metric_id": catalogue["metric_id"],
        "canonical_unit_id": catalogue["unit_id"],
        "absent_unit": "withhold",
        "source_unit_ids": [],
        "rationale": "Explicit synthetic fixture",
        **overrides,
    }
    return PilotCataloguePlan(
        schema_version=2,
        expected_catalogue_digest=catalogue_snapshot(*load_bounded_catalogue(db))[
            "catalogue_digest"
        ],
        reviewer="Synthetic fixture reviewer (not a pilot approval)",
        reviewed_at=datetime(2026, 9, 5, tzinfo=timezone.utc),
        metrics=[approval],
    )


def _activate_plan(engine, catalogue, **overrides) -> UUID:
    with Session(engine) as db:
        registration, report = register_pilot_plan(
            db, plan=_plan(db, catalogue, **overrides), operator="test-operator", activate=True
        )
        assert report["ready"], report["issues"]
        db.commit()
        return registration.id


def _spec(catalogue, method="max:v1"):
    return {
        "input": {"metric_id": str(catalogue["metric_id"]), "source_kind": "measurements"},
        "calculation": {"method": method},
        "output": {"unit_id": str(catalogue["unit_id"])},
    }


def _experiment_with_runs(client, engine, *, runs=2):
    created = client.post(
        "/api/experiments",
        headers={"Idempotency-Key": str(uuid4())},
        json={"name": "Titer study", "experiment_type": "optimization"},
    )
    assert created.status_code == 201, created.text
    experiment_id = UUID(created.json()["result"]["id"])
    with Session(engine) as db:
        rows = [
            Run(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                experiment_id=experiment_id,
                name=f"Home {index}",
                status="completed",
            )
            for index in range(runs)
        ]
        foreign = Run(
            id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, name="Unhomed", status="completed"
        )
        db.add_all([*rows, foreign])
        db.commit()
        return experiment_id, [row.id for row in rows], foreign.id


def _etag(client, experiment_id):
    return client.get(f"/api/experiments/{experiment_id}").headers["ETag"]


def _put_responses(client, experiment_id, body, *, key=None, etag=None):
    payload = body
    if (
        isinstance(body, dict)
        and "change_reason" not in body
        and any(
            isinstance(item, dict) and item.get("id") is not None
            for item in body.get("responses", ())
        )
    ):
        payload = {**body, "change_reason": "correction"}
    return client.put(
        f"/api/experiments/{experiment_id}/responses",
        json=payload,
        headers={
            "Idempotency-Key": key or str(uuid4()),
            "If-Match": etag or _etag(client, experiment_id),
        },
    )


def _recompute(client, experiment_id, body, *, key=None, etag=None, headers=None):
    request_headers = {"Idempotency-Key": key or str(uuid4())}
    if etag is not False:
        request_headers["If-Match"] = etag or _etag(client, experiment_id)
    return client.post(
        f"/api/experiments/{experiment_id}/responses/recompute",
        json=body,
        headers={**request_headers, **(headers or {})},
    )


def _versions(client, experiment_id):
    listed = client.get(f"/api/experiments/{experiment_id}/responses")
    assert listed.status_code == 200, listed.text
    return {row["label"]: row for row in listed.json()["responses"]}


def _titer_selection(client, engine, catalogue, *, runs=2):
    experiment_id, run_ids, unhomed = _experiment_with_runs(client, engine, runs=runs)
    created = _put_responses(
        client,
        experiment_id,
        {
            "responses": [
                {"label": "Titer", "position": 1, "is_primary": True, "spec": _spec(catalogue)},
            ]
        },
    )
    assert created.status_code == 200, created.text
    version_id = _versions(client, experiment_id)["Titer"]["active_spec"]["id"]
    selection = {"run_ids": [str(run) for run in run_ids], "spec_version_ids": [version_id]}
    return experiment_id, selection, unhomed


def _queued_jobs(client, engine, catalogue, *, runs):
    _activate_plan(engine, catalogue)
    experiment_id, selection, _ = _titer_selection(client, engine, catalogue, runs=runs)
    admitted = _recompute(client, experiment_id, selection)
    assert admitted.status_code == 202, admitted.text
    return experiment_id


@pytest.fixture
def retained_study(responses, guarded_database, tmp_path, request):
    """Admit one response job over a run with a retained source, so it can really publish."""
    client, engine, actor, catalogue = responses
    created = client.post(
        "/api/experiments",
        headers={"Idempotency-Key": str(uuid4())},
        json={"name": "Retained study", "experiment_type": "optimization"},
    )
    experiment_id = UUID(created.json()["result"]["id"])
    with Session(engine) as db:
        metric_identity = getattr(request, "param", None)
        if metric_identity is None:
            metric = db.get_one(MeasurementType, catalogue["metric_id"])
        else:
            metric_code, unit_symbol = metric_identity
            metric = db.scalars(select(MeasurementType).filter_by(code=metric_code)).one()
            metric.is_reviewed = True
            metric.default_unit_id = db.scalars(select(Unit.id).filter_by(symbol=unit_symbol)).one()
            catalogue = {"metric_id": metric.id, "unit_id": metric.default_unit_id}
        run = retained_run(
            db,
            metric,
            name="Retained run",
            experiment_id=experiment_id,
            unit_id=catalogue["unit_id"],
        )
        attach_retained_source(db, run, tmp_path)
        db.commit()
        run_id = run.id
    plan = {"source_unit_ids": [catalogue["unit_id"]]}
    registration_id = _activate_plan(engine, catalogue, **plan)
    written = _put_responses(
        client,
        experiment_id,
        {
            "responses": [
                {
                    "label": "Mean",
                    "position": 1,
                    "is_primary": True,
                    "spec": _spec(catalogue, "sample_mean:v1"),
                }
            ]
        },
    )
    assert written.status_code == 200, written.text
    definition = _versions(client, experiment_id)["Mean"]
    selection = {"run_ids": [str(run_id)], "spec_version_ids": [definition["active_spec"]["id"]]}
    admitted = _recompute(client, experiment_id, selection)
    assert admitted.status_code == 202, admitted.text
    return SimpleNamespace(
        client=client,
        engine=engine,
        root=tmp_path,
        database_url=guarded_database.database_url,
        experiment_id=experiment_id,
        run_id=run_id,
        response_id=definition["id"],
        selection=selection,
        catalogue=catalogue,
        plan=plan,
        registration_id=registration_id,
        job_id=response_job(engine)[1].id,
        principal_id=actor.id,
        receipt_id=UUID(admitted.headers["Command-Receipt-ID"]),
    )


def publish_under_second_plan(study) -> UUID:
    """Activate a second plan, then admit, claim and publish the study's cell under it.

    Returns the second plan's registration id.
    """
    second = _activate_plan(
        study.engine, study.catalogue, **study.plan, rationale="A second reviewed plan"
    )
    admitted = _recompute(study.client, study.experiment_id, study.selection)
    assert admitted.status_code == 202, admitted.text
    claim = claim_response(study.engine, owner="second-plan")
    publish_claimed_response(
        study.engine, claim, database_url=study.database_url, storage_root=study.root
    )
    return second


def response_kind(**policy) -> JobKind:
    """Return the response kind with ``policy`` fields replaced, as an environment would set them."""
    return replace(RESPONSE_KIND, policy=replace(RESPONSE_KIND.policy, **policy))


def claim_response(engine, kind: JobKind = RESPONSE_KIND, owner: str = "response-test"):
    """Claim the next queued response job, as the worker's loop would."""
    return transact(engine, lambda db: job_queue.claim(db, kind, owner=owner))


def claimed_job(responses, **policy) -> tuple:
    """Queue one job and claim it under ``policy``; return the engine and the claim."""
    client, engine, _, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=1)
    return engine, claim_response(engine, response_kind(**policy))


def release_claim(
    engine, claim: JobClaim, code: str, *, detail=None, backend_confirmed: bool = True
):
    """End a claim that did not publish, as the worker's loop would; return the job state."""
    return transact(
        engine,
        lambda db: job_queue.release(
            db, claim, code, detail=detail, backend_confirmed=backend_confirmed
        ),
    )


def run_claimed(
    claim: JobClaim, *, database_url, storage_root, stop=None, max_retained_bytes=8 * 1024**2
) -> JobRefused | None:
    """Run one claimed job in this process with ten minutes left; return its refusal, if any."""
    try:
        run_attempt(
            claim,
            database_url=database_url,
            storage_root=storage_root,
            max_retained_bytes=max_retained_bytes,
            stop=stop or Event(),
            wall_deadline_monotonic=monotonic() + IN_PROCESS_WALL_SECONDS,
        )
    except JobRefused as refused:
        return refused
    return None


def publish_claimed_response(
    engine, claim: JobClaim | None, *, database_url, storage_root
) -> JobClaim:
    """Publish a claimed response, retrying through the queue after a transient refusal."""
    assert claim is not None
    while True:
        refused = run_claimed(claim, database_url=database_url, storage_root=storage_root)
        if refused is None:
            return claim
        state = release_claim(engine, claim, refused.code, detail=refused.detail)
        if (
            refused.code not in RESPONSE_TRANSIENT_FAILURES
            or state != JobState.QUEUED
            or claim.attempt >= RESPONSE_KIND.policy.max_attempts
        ):
            raise refused
        retry = claim_response(engine)
        assert retry is not None and retry.job_id == claim.job_id, (claim.job_id, refused, retry)
        claim = retry


def publish_next_response(study):
    """Publish the next queued response against a retained study's storage."""
    return publish_claimed_response(
        study.engine,
        claim_response(study.engine),
        database_url=study.database_url,
        storage_root=study.root,
    )


def system_refresh(study, *, cause, selection=None):
    """Run the bounded system command for a retained study."""
    with Session(study.engine) as db:
        return execute_system_command(
            db,
            workspace_id=DEVELOPMENT_SANDBOX_ID,
            experiment_id=study.experiment_id,
            refresh=SystemRefreshRequest(
                **(study.selection if selection is None else selection), cause=cause
            ),
        )


def response_job_loop(engine, storage_root, body=None, kind: JobKind = RESPONSE_KIND, **loop):
    """Return the worker's response loop on ``engine``, running ``body`` or the real job."""
    url = engine.url.render_as_string(hide_password=False)
    return KindLoop(
        engine,
        replace(
            kind,
            body=body
            or partial(
                run_attempt,
                database_url=url,
                storage_root=storage_root,
                max_retained_bytes=8 * 1024**2,
            ),
        ),
        **loop,
    )


def computing_job(engine, started: Event):
    """Return a job body that computes until its guard refuses, as a long job would."""

    def body(claim, *, stop, wall_deadline_monotonic) -> None:
        url = engine.url.render_as_string(hide_password=False)
        control = control_engine(url, f"fermplot-response-control:{claim.token}")
        guard = ResponseGuard(
            control, claim, None, stop=stop, wall_deadline_monotonic=wall_deadline_monotonic
        )
        started.set()
        try:
            while True:
                guard.check_active()
                sleep(0.01)
        finally:
            control.dispose()

    return body


def started_thread(target, *args, **kwargs) -> Thread:
    """Start ``target`` on a thread of its own and return the thread."""
    thread = Thread(target=target, args=args, kwargs=kwargs)
    thread.start()
    return thread


def wait_until(predicate, *, timeout: float = 30) -> None:
    """Poll ``predicate`` until it holds, failing after ``timeout`` seconds."""
    deadline = monotonic() + timeout
    while not predicate():
        assert monotonic() < deadline, "the condition never held"
        sleep(0.02)


def response_job(engine) -> tuple[ResponseJob, Job]:
    """Return the only response job's subject and job rows."""
    with Session(engine) as db:
        subject, job = db.execute(
            select(ResponseJob, Job).join(Job, Job.id == ResponseJob.id)
        ).one()
        return subject, job


def settled_moves(engine, job_id: UUID) -> list[tuple[str, str]]:
    """Return the state and claim outcome of each move the worker audited for a response job."""
    with Session(engine) as db:
        moves = db.scalars(
            select(AuditLog.after_json)
            .where(
                AuditLog.target_type == "response_job",
                AuditLog.target_id == str(job_id),
                AuditLog.actor == "job-worker",
            )
            .order_by(AuditLog.id)
        ).all()
    return [(after["state"], after["attempt_outcome"]) for after in moves]


def backend_alive(engine, pid: int, started: datetime, name: str) -> bool:
    """Say whether the backend with this PID, start time and application name still runs."""
    with Session(engine) as db:
        return (
            db.scalar(
                text(
                    "SELECT count(*) FROM pg_stat_activity"
                    " WHERE pid = :pid AND backend_start = :started AND application_name = :name"
                ),
                {"pid": pid, "started": started, "name": name},
            )
            > 0
        )


def job_loop_kinds(monkeypatch, tmp_path) -> dict[str, JobKind]:
    """Return each kind the worker gives a loop, keyed by kind name."""
    for setting in ("JOB_LEASE", "HEARTBEAT", "SQL_DEADLINE", "WALL_DEADLINE"):
        monkeypatch.delenv(f"RESPONSE_{setting}_SECONDS", raising=False)
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    loop = mock.MagicMock()
    doubles = {
        "control_engine": mock.MagicMock(),
        "KindLoop": loop,
        "JobReaper": mock.MagicMock(),
        "threading": mock.MagicMock(),
    }
    for name, double in doubles.items():
        monkeypatch.setattr(job_threads, name, double)
    job_threads.start_job_threads(mock.MagicMock(), recompute_engine=mock.MagicMock())
    return {call.args[1].name: call.args[1] for call in loop.call_args_list}
