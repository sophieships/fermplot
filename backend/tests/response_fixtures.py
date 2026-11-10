"""Shared response authoring, catalogue and worker claim fixtures."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from threading import Event, Thread
from functools import partial
from time import monotonic, sleep
from unittest import mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session

from app.core.clock import utc_now
from app.core.rate_limit import limiter
from app.core.response_job_status import RESPONSE_JOB_TERMINAL, ResponseFailureCode
from app.db.database import engine as app_engine
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    MeasurementType,
    ResponseJob,
    ResponseJobAttempt,
    RetainedStorageCapacity,
    Run,
    ScientificStorageBudget,
    Unit,
    UnitAlias,
)
from app.schemas.catalogue_readiness import PilotCataloguePlan
from app.services.catalogue_readiness import catalogue_snapshot
from app.services.pilot_catalogue_plans import register_pilot_plan
from app.workers import job_threads, response_child
from app.workers.job_threads import AttemptLoop
from app.workers.process_identity import HostIdentity
from app.workers.response_control import (
    AttemptRefused,
    ResponseAttemptGuard,
    claim_next_attempt,
    control_engine,
    finalize_attempt,
)
from app.workers.job_consumers import RESPONSE_CONSUMER
from tests.migration_fixtures import _alembic


HOST = HostIdentity(boot_id=uuid4(), pid_namespace_inode=4026531836, service_instance_id=uuid4())
IN_PROCESS_WALL_SECONDS = 600


def clock_after(seconds: float):
    """Return a wall clock running ``seconds`` ahead, so a watchdog sees leases and deadlines lapse."""
    return lambda: utc_now() + timedelta(seconds=seconds)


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
    "claimed_at", "sql_deadline_at", "wall_deadline_at", "lease_expires_at", "heartbeat_at"
)


@pytest.fixture
def backdate_attempt(backdate_row):
    """Return a function that moves one attempt's claim, lease and deadlines ``age`` back."""

    def backdate(model, attempt_id: UUID, age: timedelta) -> None:
        backdate_row(
            model.__tablename__, attempt_id, age,
            *(column for column in _ATTEMPT_INSTANTS if column in model.__table__.c),
        )

    return backdate


@pytest.fixture
def responses(guarded_database, monkeypatch, api_client, principal_factory):
    limiter.reset()
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("FEATURE_PLANNING_ENABLED", "true")
    monkeypatch.setenv("FEATURE_RESPONSES_ENABLED", "true")
    engine = create_engine(guarded_database.database_url)
    with Session(engine) as db:
        seed_development(db)
        unit = Unit(id=uuid4(), symbol="g/L-synthetic", name="synthetic grams per litre", unit_type="test")
        db.add(unit)
        db.flush()
        metric = MeasurementType(
            id=uuid4(), code="synthetic_titer", name="Synthetic titer", data_type="numeric",
            default_unit_id=unit.id, is_active=True, is_reviewed=True, current_version=1,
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
    metrics = db.scalars(select(MeasurementType).order_by(MeasurementType.id)).all()
    units = db.scalars(select(Unit).order_by(Unit.id)).all()
    aliases = db.scalars(select(UnitAlias).order_by(UnitAlias.id)).all()
    approval = {
        "metric_id": catalogue["metric_id"], "canonical_unit_id": catalogue["unit_id"],
        "absent_unit": "withhold", "source_unit_ids": [], "rationale": "Explicit synthetic fixture",
        **overrides,
    }
    return PilotCataloguePlan(
        schema_version=2,
        expected_catalogue_digest=catalogue_snapshot(metrics, units, aliases)["catalogue_digest"],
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
        "/api/experiments", headers={"Idempotency-Key": str(uuid4())},
        json={"name": "Titer study", "experiment_type": "optimization"},
    )
    assert created.status_code == 201, created.text
    experiment_id = UUID(created.json()["result"]["id"])
    with Session(engine) as db:
        rows = [
            Run(id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, experiment_id=experiment_id,
                name=f"Home {index}", status="completed")
            for index in range(runs)
        ]
        foreign = Run(id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, name="Unhomed", status="completed")
        db.add_all([*rows, foreign])
        db.commit()
        return experiment_id, [row.id for row in rows], foreign.id


def _etag(client, experiment_id):
    return client.get(f"/api/experiments/{experiment_id}").headers["ETag"]


def _put_responses(client, experiment_id, body, *, key=None, etag=None):
    return client.put(
        f"/api/experiments/{experiment_id}/responses", json=body,
        headers={"Idempotency-Key": key or str(uuid4()), "If-Match": etag or _etag(client, experiment_id)},
    )


def _recompute(client, experiment_id, body, *, key=None, etag=None, headers=None):
    request_headers = {"Idempotency-Key": key or str(uuid4())}
    if etag is not False:
        request_headers["If-Match"] = etag or _etag(client, experiment_id)
    return client.post(
        f"/api/experiments/{experiment_id}/responses/recompute", json=body,
        headers={**request_headers, **(headers or {})},
    )


def _versions(client, experiment_id):
    listed = client.get(f"/api/experiments/{experiment_id}/responses")
    assert listed.status_code == 200, listed.text
    return {row["label"]: row for row in listed.json()["responses"]}


def _titer_selection(client, engine, catalogue, *, runs=2):
    experiment_id, run_ids, unhomed = _experiment_with_runs(client, engine, runs=runs)
    created = _put_responses(client, experiment_id, {"responses": [
        {"label": "Titer", "position": 1, "is_primary": True, "spec": _spec(catalogue)},
    ]})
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


def _claim(db, **overrides):
    return claim_next_attempt(db, host=HOST, supervisor_pid=4242, supervisor_start_ticks=1, **overrides)


def claimed_job(responses, **bounds):
    """Queue one job and claim its attempt; return the engine and the claim."""
    client, engine, _, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=1)
    with Session(engine) as db:
        return engine, _claim(db, **bounds)


def finalize_proven(engine, claimed, code, actor_name="test"):
    """Finalise an attempt whose child exit and backend absence are both proven."""
    with Session(engine) as db:
        state = finalize_attempt(
            db,
            job_id=claimed.job_id,
            attempt_id=claimed.attempt_id,
            token=claimed.token,
            code=code,
            exit_confirmed=True,
            backend_confirmed=True,
            actor_name=actor_name,
        )
        db.commit()
    return state


def run_claimed(claimed, *, database_url, storage_root, stop=None) -> dict:
    """Run one claimed attempt in this process, as its child would, with ten minutes left."""
    return response_child.run_attempt(
        claimed, database_url=database_url, storage_root=storage_root,
        max_retained_bytes=8 * 1024**2, stop=stop or Event(),
        wall_deadline_monotonic=monotonic() + IN_PROCESS_WALL_SECONDS,
    )


def retained_allowance(engine, storage_root) -> None:
    """Configure the volume under ``storage_root`` and a sandbox budget so publication can reserve."""
    with Session(engine) as db:
        db.add(RetainedStorageCapacity(
            id=1, volume_device=storage_root.stat().st_dev, minimum_free_bytes=0,
            reserved_bytes=0, measurement_digest="a" * 64,
        ))
        db.add(ScientificStorageBudget(
            workspace_id=DEVELOPMENT_SANDBOX_ID, retained_limit_bytes=64 * 1024**2,
            accounted_bytes=0, reserved_bytes=0, measurement_digest="a" * 64,
        ))
        db.commit()


def response_job_loop(engine, storage_root, body=None, **settings) -> AttemptLoop:
    """Return the worker's response job loop on ``engine``, running ``body`` or the real job."""
    url = engine.url.render_as_string(hide_password=False)
    return AttemptLoop(
        engine,
        host=HOST,
        start_ticks=0,
        consumer=RESPONSE_CONSUMER,
        body=body or partial(
            response_child.run_attempt, database_url=url, storage_root=storage_root,
            max_retained_bytes=8 * 1024**2,
        ),
        **settings,
    )


def computing_job(engine, started: Event):
    """Return a job body that computes until its attempt guard refuses, as a long job would."""
    url = engine.url.render_as_string(hide_password=False)

    def body(claimed, *, stop, wall_deadline_monotonic) -> dict:
        control = control_engine(url, f"fermplot-response-control:{claimed.attempt_id}")
        guard = ResponseAttemptGuard(
            control, claimed, stop=stop, wall_deadline_monotonic=wall_deadline_monotonic
        )
        started.set()
        try:
            while True:
                guard.check_active()
                sleep(0.01)
        except AttemptRefused as refused:
            return {"outcome": "failed", "code": refused.code, "transient": False}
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


def response_attempts(engine) -> list[ResponseJobAttempt]:
    """Return every response attempt in attempt order."""
    with Session(engine) as db:
        return db.scalars(
            select(ResponseJobAttempt).order_by(ResponseJobAttempt.attempt_number)
        ).all()


def response_job(engine) -> ResponseJob:
    """Return the only response job."""
    with Session(engine) as db:
        return db.scalars(select(ResponseJob)).one()


def backend_alive(engine, pid: int, started: datetime, name: str) -> bool:
    """Say whether the backend with this PID, start time and application name still runs."""
    with Session(engine) as db:
        return db.scalar(
            text(
                "SELECT count(*) FROM pg_stat_activity"
                " WHERE pid = :pid AND backend_start = :started AND application_name = :name"
            ),
            {"pid": pid, "started": started, "name": name},
        ) > 0


def claim_under(engine, host: HostIdentity):
    """Claim the next queued attempt under ``host``'s boot and PID namespace."""
    with Session(engine) as db:
        return claim_next_attempt(db, host=host, supervisor_pid=4242, supervisor_start_ticks=1)


def job_loop_settings(monkeypatch, tmp_path, family: str) -> dict:
    """Return the keyword arguments the worker gives the ``response`` or ``artifact`` attempt loop."""
    for setting in ("ATTEMPT_LEASE", "HEARTBEAT", "SQL_DEADLINE", "WALL_DEADLINE"):
        monkeypatch.delenv(f"RESPONSE_{setting}_SECONDS", raising=False)
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    loop = mock.MagicMock()
    doubles = {
        "local_identity": lambda: (mock.MagicMock(), 0), "control_engine": mock.MagicMock(),
        "AttemptLoop": loop, "PreviewLoop": mock.MagicMock(), "ResponseWatchdog": mock.MagicMock(),
        "threading": mock.MagicMock(),
    }
    for name, double in doubles.items():
        monkeypatch.setattr(job_threads, name, double)
    job_threads.start_job_threads(mock.MagicMock())
    return loop.call_args_list[["response", "artifact"].index(family)].kwargs


_PROBE_COPIED = (
    "workspace_id, experiment_id, batch_id, response_id, spec_version_id, request_hash, "
    "method, implementation_digest, plan_registration_id, plan_digest, principal_id, "
    "principal_type, actor_name, credential_kind, session_id, credential_expires_at, "
    "api_key_fingerprint, resolver_implementation_digest, run_data_revision, catalogue_epoch, "
    "dependency_digest"
)


@dataclass(frozen=True)
class ResponseJobProbe:
    """Insert response jobs in any state, each a copy of one admitted job on its own run."""

    template_id: UUID
    workspace_id: UUID
    analysis_run_id: UUID
    analysis_result_id: UUID

    def insert(self, connection, state: str) -> UUID:
        """Insert a job in ``state`` with the outcome columns that state requires."""
        run_id = connection.execute(
            text(
                "INSERT INTO runs (workspace_id, name, status) "
                "VALUES (:workspace_id, 'machine probe', 'draft') RETURNING id"
            ),
            {"workspace_id": self.workspace_id},
        ).scalar_one()
        return connection.execute(
            text(
                f"INSERT INTO response_jobs ({_PROBE_COPIED}, run_id, state, attempt_count, "
                "failure_code, analysis_run_id, analysis_result_id, cancel_requested_at, "
                f"finished_at) SELECT {_PROBE_COPIED}, :run_id, :state, :attempts, "
                ":failure_code, :analysis_run_id, :analysis_result_id, :cancel, :finished "
                "FROM response_jobs WHERE id = :template_id RETURNING id"
            ),
            {
                "template_id": self.template_id,
                "run_id": run_id,
                "state": state,
                "attempts": 0 if state in {"queued", "cancelled"} else 1,
                **self.outcome(state),
                "cancel": utc_now() if state == "cancelled" else None,
                "finished": utc_now() if RESPONSE_JOB_TERMINAL.holds(state) else None,
            },
        ).scalar_one()

    def outcome(self, state: str) -> dict:
        """Return the outcome columns a job in ``state`` carries and no move computes."""
        succeeded = state == "succeeded"
        return {
            "failure_code": ResponseFailureCode.INTERNAL_ERROR if state == "failed" else None,
            "analysis_run_id": self.analysis_run_id if succeeded else None,
            "analysis_result_id": self.analysis_result_id if succeeded else None,
        }


@pytest.fixture
def response_job_probe(responses):
    """Admit one job and record an execution a succeeded probe job can name."""
    client, engine, _actor, catalogue = responses
    experiment_id = _queued_jobs(client, engine, catalogue, runs=1)
    with engine.begin() as connection:
        job = connection.execute(
            text("SELECT id, workspace_id, run_id FROM response_jobs WHERE experiment_id = :id"),
            {"id": experiment_id},
        ).one()
        analysis_run_id = connection.execute(
            text(
                "INSERT INTO analysis_runs (workspace_id, run_id, analysis_type, method_version) "
                "VALUES (:workspace_id, :run_id, 'growth_rate', 'legacy:v1') RETURNING id"
            ),
            {"workspace_id": job.workspace_id, "run_id": job.run_id},
        ).scalar_one()
        analysis_result_id = connection.execute(
            text(
                "INSERT INTO analysis_results (analysis_run_id, result_type) "
                "VALUES (:id, 'growth_rate') RETURNING id"
            ),
            {"id": analysis_run_id},
        ).scalar_one()
    return ResponseJobProbe(job.id, job.workspace_id, analysis_run_id, analysis_result_id)


def stored_response_jobs() -> list:
    """Return every stored response job as JSON, in id order."""
    with app_engine.connect() as connection:
        return connection.execute(
            text("SELECT to_jsonb(j) FROM response_jobs j ORDER BY id")
        ).scalars().all()


def downgrade_keeping_response_jobs(target, revision: str) -> None:
    """Downgrade ``target`` to ``revision`` and assert every stored response job is unchanged."""
    stored = stored_response_jobs()
    downgraded = _alembic(target, "downgrade", revision)
    assert downgraded.returncode == 0, downgraded.stderr
    assert stored_response_jobs() == stored
